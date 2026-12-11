"""Review graph tests: fake model, fake Telegram, fake database, checkpoints kept in memory."""

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command
from pydantic import ValidationError

from lang_agent.jobs.review_graph import ReviewContext, build_review_graph, start_state, thread_config

# Shared synthetic data and the fake model that answers from a queue.
from test_resume import ASSESSMENT, CONTACT, DRAFT, EVIDENCE, POSTING, SequenceModel

SECOND_DRAFT = DRAFT.model_copy(update={"summary": "A shorter summary."})


class Recorder:
    """Stands in for Telegram and the database: remembers what the graph asked them to do."""

    def __init__(self):
        self.sent = []       # (identity, version) for every draft shown to you
        self.feedback = []   # the feedback each draft was shown with
        self.statuses = []   # every status the graph set

    def send_review(self, identity, version, pdf_path, posting, assessment, feedback):
        assert posting.identity == identity and assessment.score == ASSESSMENT.score  # real objects, rebuilt
        self.sent.append((identity, version))
        self.feedback.append(feedback)

    def set_status(self, identity, status):
        self.statuses.append(status)


def make_context(model, tmp_path, recorder):
    return ReviewContext(model=model, evidence=EVIDENCE, contact=CONTACT, resume_dir=tmp_path,
                         send_review=recorder.send_review, set_status=recorder.set_status)


def start(graph, model, tmp_path, recorder):
    """Start a run for POSTING: it drafts v1, sends it and pauses."""
    return graph.invoke(start_state(POSTING, ASSESSMENT), thread_config(POSTING.identity),
                        context=make_context(model, tmp_path, recorder))


def answer(graph, model, tmp_path, recorder, **reply):
    """Resume the paused run with your answer, as the bot will."""
    return graph.invoke(Command(resume=reply), thread_config(POSTING.identity),
                        context=make_context(model, tmp_path, recorder))


def test_first_run_drafts_sends_and_pauses(tmp_path):
    graph, recorder = build_review_graph(InMemorySaver()), Recorder()

    result = start(graph, SequenceModel(DRAFT.model_dump()), tmp_path, recorder)

    assert "__interrupt__" in result                                    # it paused...
    assert graph.get_state(thread_config(POSTING.identity)).next == ("review",)  # ...waiting for you
    assert recorder.sent == [(POSTING.identity, 1)]
    assert recorder.statuses == ["awaiting_review"]
    assert (tmp_path / "greenhouse_101-v1.pdf").exists()


def test_revise_drafts_v2_with_your_feedback_and_pauses_again(tmp_path):
    graph, recorder = build_review_graph(InMemorySaver()), Recorder()
    model = SequenceModel(DRAFT.model_dump(), SECOND_DRAFT.model_dump())  # one answer per draft
    start(graph, model, tmp_path, recorder)

    answer(graph, model, tmp_path, recorder, action="revise", feedback="Shorten the summary.")

    second_prompt = model.calls[1][1].content
    assert "Shorten the summary." in second_prompt
    assert "Previous draft:" in second_prompt
    assert recorder.sent == [(POSTING.identity, 1), (POSTING.identity, 2)]
    assert recorder.feedback == [None, "Shorten the summary."]  # v2 is shown with the changes you asked for
    state = graph.get_state(thread_config(POSTING.identity))
    assert state.next == ("review",)
    assert state.values["version"] == 2
    assert state.values["draft"]["summary"] == "A shorter summary."
    assert state.values["feedback"] is None  # used up by the v2 draft
    assert (tmp_path / "greenhouse_101-v2.pdf").exists()


def test_approve_finishes_the_run(tmp_path):
    graph, recorder = build_review_graph(InMemorySaver()), Recorder()
    model = SequenceModel(DRAFT.model_dump())
    start(graph, model, tmp_path, recorder)

    answer(graph, model, tmp_path, recorder, action="approve")

    assert recorder.statuses == ["awaiting_review", "approved"]
    assert graph.get_state(thread_config(POSTING.identity)).next == ()  # finished
    assert len(model.calls) == 1                                        # no extra draft


def test_decline_finishes_the_run(tmp_path):
    graph, recorder = build_review_graph(InMemorySaver()), Recorder()
    model = SequenceModel(DRAFT.model_dump())
    start(graph, model, tmp_path, recorder)

    answer(graph, model, tmp_path, recorder, action="decline")

    assert recorder.statuses == ["awaiting_review", "declined"]
    assert graph.get_state(thread_config(POSTING.identity)).next == ()


def test_an_unknown_answer_is_refused_and_the_run_stays_paused(tmp_path):
    graph, recorder = build_review_graph(InMemorySaver()), Recorder()
    model = SequenceModel(DRAFT.model_dump())
    start(graph, model, tmp_path, recorder)

    with pytest.raises(ValidationError):
        answer(graph, model, tmp_path, recorder, action="maybe later")

    assert graph.get_state(thread_config(POSTING.identity)).next == ("review",)
