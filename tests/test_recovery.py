"""Finishing reviews that a redeploy or crash cut off, and the per-job lock. No database: fakes only."""

from contextlib import nullcontext
from types import SimpleNamespace

import pytest

from lang_agent.jobs import review_runner as runner

from test_resume import ASSESSMENT, POSTING


@pytest.mark.parametrize("status, step, unfinished", [
    ("assessed", None, True),                      # the run never started
    ("assessed", ("draft",), True),                # cut off while drafting
    ("assessed", ("send_for_review",), True),      # cut off while sending
    ("assessed", ("review",), False),              # sent; cut off just before the status update
    ("awaiting_review", ("review",), False),       # waiting for you: the normal case
    ("awaiting_review", ("draft",), True),         # a revision was cut off
    ("awaiting_review", (), False),                # finished
    ("approved", None, False),                     # done with
    ("rejected", None, False),
])
def test_needs_finishing(status, step, unfinished):
    assert runner.needs_finishing(status, step) is unfinished


@pytest.fixture
def recorder(monkeypatch):
    calls = []
    monkeypatch.setattr(runner, "claim_review", lambda identity: nullcontext())
    monkeypatch.setattr(runner, "_start", lambda context, posting, assessment: calls.append("start"))
    monkeypatch.setattr(runner, "_continue", lambda context, identity: calls.append("continue"))
    return calls


@pytest.mark.parametrize("step, expected, sent", [
    (None, ["start"], True),                       # never started: start from the beginning
    (("draft",), ["continue"], True),              # cut off: continue from the saved step
    (("review",), [], False),                      # someone else finished it meanwhile: nothing to do
])
def test_finish_review_starts_or_continues(monkeypatch, recorder, step, expected, sent):
    monkeypatch.setattr(runner, "next_step", lambda identity: step)

    assert runner.finish_review("context", POSTING, ASSESSMENT, "assessed") is sent
    assert recorder == expected


class FakeLockConnection:
    def __init__(self, free):
        self.free, self.autocommit, self.closed = free, False, False

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.closed = True                         # closing the connection releases the lock

    def execute(self, sql, params):
        assert "pg_try_advisory_lock" in sql and params == (runner.REVIEW_LOCK_SPACE, POSTING.identity)
        return SimpleNamespace(fetchone=lambda: (self.free,))


def test_claim_review_holds_the_lock_while_working(monkeypatch):
    connection = FakeLockConnection(free=True)
    monkeypatch.setattr(runner, "open_connection", lambda: connection)

    with runner.claim_review(POSTING.identity):
        assert connection.autocommit and not connection.closed     # held during the work
    assert connection.closed                                       # released after


def test_claim_review_refuses_a_job_someone_else_is_working_on(monkeypatch):
    monkeypatch.setattr(runner, "open_connection", lambda: FakeLockConnection(free=False))

    with pytest.raises(runner.ReviewBusy, match="being worked on right now"):
        with runner.claim_review(POSTING.identity):
            pytest.fail("must not run while another process holds the job")


def test_every_graph_entry_point_claims_the_job_first(monkeypatch):
    claimed = []

    def busy(identity):
        claimed.append(identity)
        raise runner.ReviewBusy(identity)
    monkeypatch.setattr(runner, "claim_review", busy)

    for call in (lambda: runner.start_review("context", POSTING, ASSESSMENT),
                 lambda: runner.answer_review("context", POSTING.identity, "approve"),
                 lambda: runner.retry_review("context", POSTING.identity),
                 lambda: runner.finish_review("context", POSTING, ASSESSMENT, "assessed")):
        with pytest.raises(runner.ReviewBusy):
            call()
    assert claimed == [POSTING.identity] * 4
