"""Tests for the review buttons, the PDF sender and the bot's tap / feedback handling.

Telegram, the model and the database are all faked: nothing is sent anywhere.
"""

import asyncio
import json
from types import SimpleNamespace

import pytest
import requests

from lang_agent.delivery import bot, telegram
from lang_agent.jobs.review_runner import should_draft

from test_resume import ASSESSMENT, POSTING

IDENTITY = "greenhouse:4001215201"


# ---- buttons and the PDF sender ----

def test_buttons_round_trip():
    buttons = telegram.review_buttons(IDENTITY, 2)

    assert [label for label, _ in buttons] == ["Approve", "Request changes", "Decline"]
    assert [telegram.parse_review_button(data) for _, data in buttons] == [
        ("approve", 2, IDENTITY), ("revise", 2, IDENTITY), ("decline", 2, IDENTITY)]


def test_button_data_longer_than_telegram_allows_is_refused():
    with pytest.raises(ValueError):
        telegram.review_buttons("x" * 70, 1)


def test_send_review_sends_one_message_with_the_pdf_details_and_buttons(monkeypatch, tmp_path):
    pdf = tmp_path / "resume.pdf"
    pdf.write_bytes(b"%PDF-1.7 fake")
    posts = []  # every call to Telegram, in order

    def fake_post(url, json=None, data=None, files=None, timeout=None):
        content = files["document"][1].read() if files else None
        posts.append(SimpleNamespace(url=url, json=json, data=data, files=files, content=content))
        return SimpleNamespace(ok=True)

    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "test-token")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "123")
    monkeypatch.setattr(telegram.requests, "post", fake_post)
    monkeypatch.setattr(telegram.time, "sleep", lambda seconds: None)

    telegram.send_review(POSTING.identity, 2, str(pdf), POSTING, ASSESSMENT, feedback="Shorten the summary.")

    [document] = posts                                               # exactly one message
    assert document.url.endswith("/sendDocument")
    assert document.data["chat_id"] == "123"
    caption = document.data["caption"]
    assert caption.startswith("Resume v2: 8/10 APPLY")
    assert "Changes you asked for: Shorten the summary." in caption
    assert "Junior Software Engineer" in caption and "Gaps:" in caption
    keyboard = json.loads(document.data["reply_markup"])["inline_keyboard"]
    assert [button["callback_data"] for button in keyboard[0]] == [
        f"approve|2|{POSTING.identity}", f"revise|2|{POSTING.identity}", f"decline|2|{POSTING.identity}"]
    assert document.files["document"][0] == "resume.pdf" and document.content == b"%PDF-1.7 fake"


def test_review_caption_has_the_assessment():
    text = telegram.review_caption(1, POSTING, ASSESSMENT)
    assert "Changes you asked for" not in text                      # v1 has no feedback
    for part in ("8/10 APPLY", "Acme", POSTING.url, "Eligible from Singapore: yes", "Why:", "Gaps:", "SQL"):
        assert part in text


def test_review_caption_fits_telegrams_limit_and_counts_the_gaps_left_out():
    many_gaps = [f"Gap number {n}: " + "missing experience " * 10 for n in range(20)]
    text = telegram.review_caption(1, POSTING, ASSESSMENT.model_copy(update={"gaps": many_gaps}))

    assert len(text) <= telegram.MAX_CAPTION_LENGTH
    shown = text.count("• Gap number")
    assert 0 < shown < 20
    assert text.endswith(f"(+{20 - shown} more)")                   # says how many were cut
    assert all(len(line) <= telegram.BULLET_LENGTH + 2 for line in text.splitlines())  # "• " + bullet


def test_should_draft():
    assert should_draft(ASSESSMENT)                                         # apply, eligible
    assert not should_draft(ASSESSMENT.model_copy(update={"verdict": "skip"}))
    assert not should_draft(ASSESSMENT.model_copy(update={"eligibility": "no"}))
    assert should_draft(ASSESSMENT.model_copy(update={"verdict": "maybe", "eligibility": "unclear"}))


# ---- the bot's handlers, with fake Telegram objects ----

OWNER = 123


class FakeMessage:
    def __init__(self, text=""):
        self.text = text
        self.message_id = 7
        self.replies = []

    async def reply_text(self, text, reply_markup=None):
        self.replies.append((text, reply_markup))


class FakeQuery:
    def __init__(self, data):
        self.data = data
        self.message = FakeMessage()
        self.buttons_removed = False

    async def answer(self):
        pass

    async def edit_message_reply_markup(self, reply_markup=None):
        self.buttons_removed = True


class Calls:
    """Replaces the review runner: records what the bot asked for instead of running the graph."""

    def __init__(self, waiting_version=1, fail=False):
        self.waiting_version = waiting_version
        self.fail = fail
        self.answers = []
        self.retries = []

    def waiting_review(self, identity):
        if self.waiting_version is None:
            return None
        return {"version": self.waiting_version, "posting": {"url": "https://example.com/jobs/101"}}

    def answer_review(self, context, identity, action, feedback=None):
        if self.fail:
            raise TimeoutError("model timed out")
        self.answers.append((identity, action, feedback))

    def retry_review(self, context, identity):
        self.retries.append(identity)


@pytest.fixture
def calls(monkeypatch):
    def install(**options):
        fake = Calls(**options)
        monkeypatch.setattr(bot, "CHAT_ID", OWNER)
        monkeypatch.setattr(bot, "waiting_review", fake.waiting_review)
        monkeypatch.setattr(bot, "answer_review", fake.answer_review)
        monkeypatch.setattr(bot, "retry_review", fake.retry_review)
        return fake
    return install


def make_context():
    return SimpleNamespace(bot_data={"review_context": "review-context"}, user_data={})


def tap(data, context, chat_id=OWNER):
    query = FakeQuery(data)
    update = SimpleNamespace(callback_query=query, effective_chat=SimpleNamespace(id=chat_id))
    asyncio.run(bot.handle_review_button(update, context))
    return query


def send(text, context):
    message = FakeMessage(text)
    update = SimpleNamespace(effective_message=message)
    asyncio.run(bot.handle_posting(update, context))
    return message


def last_reply(message):
    return message.replies[-1][0]


def test_approve_resumes_the_run_and_sends_the_apply_link(calls):
    fake, context = calls(), make_context()

    query = tap(f"approve|1|{IDENTITY}", context)

    assert fake.answers == [(IDENTITY, "approve", None)]
    assert query.buttons_removed
    assert "https://example.com/jobs/101" in last_reply(query.message)


def test_decline_resumes_the_run(calls):
    fake, context = calls(), make_context()

    query = tap(f"decline|1|{IDENTITY}", context)

    assert fake.answers == [(IDENTITY, "decline", None)]
    assert "Declined" in last_reply(query.message)


def test_tap_on_an_old_version_is_ignored(calls):
    fake, context = calls(waiting_version=2), make_context()

    query = tap(f"approve|1|{IDENTITY}", context)

    assert fake.answers == []
    assert not query.buttons_removed
    assert "no longer waiting" in last_reply(query.message)


def test_tap_from_another_chat_is_ignored(calls):
    fake, context = calls(), make_context()

    query = tap(f"approve|1|{IDENTITY}", context, chat_id=999)

    assert fake.answers == [] and query.message.replies == []


def test_request_changes_then_your_next_message_is_the_feedback(calls):
    fake, context = calls(), make_context()

    query = tap(f"revise|1|{IDENTITY}", context)
    assert fake.answers == []                                    # nothing drafted yet
    assert "What should change?" in last_reply(query.message)

    message = send("Shorten the summary.", context)              # short text: still treated as feedback

    assert fake.answers == [(IDENTITY, "revise", "Shorten the summary.")]
    assert "Redrafting" in message.replies[0][0]
    assert bot.REVISING not in context.user_data                 # the next message is a normal paste again


def test_cancel_brings_the_buttons_back(calls):
    calls()
    context = make_context()
    tap(f"revise|1|{IDENTITY}", context)

    message = FakeMessage("/cancel")
    asyncio.run(bot.cancel_command(SimpleNamespace(effective_message=message), context))

    text, keyboard = message.replies[-1]
    assert "keeping resume v1" in text
    assert [button.callback_data for button in keyboard.inline_keyboard[0]] == [
        f"approve|1|{IDENTITY}", f"revise|1|{IDENTITY}", f"decline|1|{IDENTITY}"]


def test_a_failed_step_can_be_retried(calls):
    fake, context = calls(fail=True), make_context()

    query = tap(f"approve|1|{IDENTITY}", context)
    assert "/retry" in last_reply(query.message)
    assert context.user_data[bot.FAILED] == IDENTITY

    message = FakeMessage("/retry")
    asyncio.run(bot.retry_command(SimpleNamespace(effective_message=message), context))

    assert fake.retries == [IDENTITY]
    assert bot.FAILED not in context.user_data


def test_a_tap_on_a_job_a_search_is_drafting_says_so(calls, monkeypatch):
    calls()

    def busy(context, identity, action, feedback=None):
        raise bot.ReviewBusy(identity)
    monkeypatch.setattr(bot, "answer_review", busy)
    context = make_context()

    query = tap(f"approve|1|{IDENTITY}", context)

    assert "A search is working on this job right now" in last_reply(query.message)
    assert bot.FAILED not in context.user_data                     # not a failure, so nothing to /retry



# ---- links instead of pasted text ----

def link_context(monkeypatch, posting=None, fail=False):
    def fake_link(url):
        if fail:
            raise requests.HTTPError("404")
        return posting
    monkeypatch.setattr(bot, "posting_from_link", fake_link)
    monkeypatch.setattr(bot, "assess_and_save", lambda model, evidence, p: ASSESSMENT)
    context = make_context()
    context.bot_data.update(model="model", evidence=[])
    return context


def test_a_link_to_a_site_without_a_job_feed_asks_for_the_text(monkeypatch):
    context = link_context(monkeypatch, posting=None)

    message = send("https://sg.jobstreet.com/job/12345678", context)

    assert last_reply(message).startswith("I can't open links from sg.jobstreet.com")
    assert "paste it here" in last_reply(message)


def test_a_link_to_a_job_feed_is_assessed(monkeypatch):
    drafts = []
    context = link_context(monkeypatch, posting=POSTING)
    monkeypatch.setattr(bot, "should_draft", lambda a: False)   # stop before drafting
    monkeypatch.setattr(bot, "run_review_step", lambda *args: drafts.append(args))

    message = send("https://jobs.lever.co/acme/0b6c7a9e-1111-2222-3333-444455556666", context)

    assert any(POSTING.title in text for text, _ in message.replies)   # the assessment was sent
    assert last_reply(message).startswith("Not drafting a resume")


def test_a_link_to_a_job_that_was_taken_down_says_so(monkeypatch):
    context = link_context(monkeypatch, fail=True)

    message = send("https://jobs.lever.co/acme/0b6c7a9e-1111-2222-3333-444455556666", context)

    assert "taken down" in last_reply(message)
