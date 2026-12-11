"""A monitor run and the bot's /search, with every outside service replaced by a fake."""

import asyncio
from contextlib import nullcontext
from types import SimpleNamespace

import pytest

from lang_agent.delivery import bot
from lang_agent.jobs import monitor

from test_resume import ASSESSMENT, POSTING


def posting(n):
    return POSTING.model_copy(update={"external_id": str(n), "title": f"Job {n}"})


class FakeMonitor:
    """Installs fakes for everything a monitor run touches and records what happens."""

    def __init__(self, monkeypatch, verdicts, filtered_out=0, failing_drafts=()):
        # verdicts: one (score, verdict) per posting that passes the filter
        self.postings = [posting(n) for n in range(len(verdicts) + filtered_out)]
        self.assessments = {p.identity: ASSESSMENT.model_copy(update={"score": s, "verdict": v})
                            for p, (s, v) in zip(self.postings, verdicts)}
        self.failing = {posting(n).identity for n in failing_drafts}
        self.messages, self.drafted = [], []

        for name, fake in {
            "setup_database": lambda: None,
            "create_chat_model": lambda timeout: "model",
            "sync_profile_safely": lambda model: None,
            "load_profile": lambda folder: [],
            "make_review_context": lambda model, evidence: "context",
            "fetch_postings": lambda: self.postings,
            "open_connection": nullcontext,
            "insert_into_postings": lambda connection, p: True,           # everything is new
            "passes_filter": lambda p: p.identity in self.assessments,
            "update_posting_status": lambda **kwargs: None,
            "update_posting_assessment": lambda **kwargs: None,
            "batch_assess": lambda model, postings, evidences: ((p, self.assessments[p.identity]) for p in postings),
            "try_start_review": self.try_start_review,
            "send_text": self.messages.append,
        }.items():
            monkeypatch.setattr(monitor, name, fake)

    def try_start_review(self, context, p, a):
        self.drafted.append(p.title)
        return p.identity not in self.failing


def test_every_apply_and_maybe_job_gets_a_resume_best_score_first(monkeypatch):
    verdicts = [(8, "apply"), (4, "maybe"), (2, "skip"), (7, "apply"), (5, "maybe"),
                (6, "maybe"), (3, "skip"), (9, "apply"), (4, "maybe")]   # 7 worth applying: more than the old cap of 5
    fake = FakeMonitor(monkeypatch, verdicts, filtered_out=3)

    summary = monitor.run_monitor()

    assert fake.drafted == ["Job 7", "Job 0", "Job 3", "Job 5", "Job 4", "Job 1", "Job 8"]  # all 7, by score
    assert summary == monitor.MonitorSummary(fetched=12, new=12, shortlisted=9, assessed=9,
                                             worth_applying=7, drafted=7)


def test_progress_messages_tell_you_each_stage(monkeypatch):
    monkeypatch.setattr(monitor, "PROGRESS_EVERY", 2)
    fake = FakeMonitor(monkeypatch, [(8, "apply"), (5, "maybe"), (2, "skip"), (6, "maybe"), (3, "skip")],
                       failing_drafts=[1])

    monitor.run_monitor()

    first, *middle, drafting, done = fake.messages
    assert first.startswith("Searching: 5 new postings, 5 passed the filter.")
    assert middle == ["Assessed 2 of 5...", "Assessed 4 of 5..."]
    assert drafting.startswith("Assessed 5: 1 apply, 2 maybe. Drafting 3 resumes, 2 at a time")
    assert done == "Search done: 2 of 3 resumes sent for review. Failed: Job 1. Paste those jobs into the chat to try again."


def test_a_scheduled_run_with_nothing_new_is_silent_but_search_always_answers(monkeypatch):
    fake = FakeMonitor(monkeypatch, verdicts=[], filtered_out=4)   # 4 new postings, none pass the filter

    monitor.run_monitor()                                          # scheduled
    assert fake.messages == []

    monitor.run_monitor(quiet_when_nothing_new=False)              # /search
    assert fake.messages == ["Search done: 4 new postings, none passed the filter."]


def test_a_failed_progress_message_does_not_stop_the_run(monkeypatch):
    fake = FakeMonitor(monkeypatch, [(8, "apply")])

    def telegram_down(text):
        raise ConnectionError("Telegram is down")
    monkeypatch.setattr(monitor, "send_text", telegram_down)

    assert monitor.run_monitor().drafted == 1
    assert fake.drafted == ["Job 0"]


# ---- /search in the bot ----

class FakeApplication:
    def __init__(self):
        self.tasks = []

    def create_task(self, coroutine, update=None):
        self.tasks.append(coroutine)


def search(context):
    message = SimpleNamespace(replies=[])

    async def reply_text(text, reply_markup=None):
        message.replies.append(text)
    message.reply_text = reply_text
    asyncio.run(bot.search_command(SimpleNamespace(effective_message=message), context))
    return message


@pytest.fixture
def context():
    return SimpleNamespace(bot_data={"review_context": SimpleNamespace(evidence=[])},
                           user_data={}, application=FakeApplication())


def test_search_starts_in_the_background_and_only_once(context):
    first = search(context)
    second = search(context)                                       # while the first is still running

    assert first.replies == ["Starting a search of the job boards..."]
    assert "already running" in second.replies[0]
    assert len(context.application.tasks) == 1                     # one background search, not two
    context.application.tasks[0].close()                           # never run it: this test only starts it


def test_background_search_runs_the_monitor_then_reloads_the_evidence(monkeypatch, context):
    runs = []
    monkeypatch.setattr(bot, "run_monitor", lambda quiet_when_nothing_new: runs.append(quiet_when_nothing_new))
    monkeypatch.setattr(bot, "load_profile", lambda folder: ["fresh evidence"])
    message = search(context)

    asyncio.run(context.application.tasks[0])                     # now let the background part run

    assert runs == [False]                                         # /search always answers, even with nothing new
    assert context.bot_data["evidence"] == ["fresh evidence"]
    assert context.bot_data[bot.SEARCHING] is False                # a new /search may start again
    assert message.replies == ["Starting a search of the job boards..."]


def test_a_failed_search_is_reported_and_can_be_started_again(monkeypatch, context):
    def broken(quiet_when_nothing_new):
        raise ConnectionError("job board unreachable")
    monkeypatch.setattr(bot, "run_monitor", broken)
    message = search(context)

    asyncio.run(context.application.tasks[0])

    assert message.replies[-1].startswith("Search failed: ConnectionError")
    assert context.bot_data[bot.SEARCHING] is False
