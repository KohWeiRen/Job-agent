"""Start, answer, check and recover review runs. Used by the monitor (to start and recover)
and the bot (to answer).

Each function opens its own Postgres checkpointer and closes it again, so separate programs
and threads never share a database connection. The checkpointer is where a paused run lives
between "the draft was sent" and "you tapped a button".

Every function that runs the graph first claims the job's lock (claim_review), so the bot and
the monitor can never work on the same job at once, for example a /search recovering a job
while you revise it.
"""

from contextlib import contextmanager

from ..delivery.telegram import send_review
from ..infrastructure.config import DEFAULT_RESUME_DIR
from ..infrastructure.db import open_connection, open_postgres_checkpointer
from ..profile.evidenceSchema import EvidenceItem
from .assessment import Assessment
from .postings import Posting
from .resume import Contact, load_contact
from .review_graph import ReviewContext, build_review_graph, start_state, thread_config
from .store import update_posting_status
from langgraph.types import Command

# A resume draft is long model output (about 2 minutes); the default 60 s timeout is too short.
DRAFT_MODEL_TIMEOUT = 240
DRAFT_WORKERS = 2  # resumes drafted at the same time in a monitor run: the rate limit on drafting

# Review locks use Postgres's two-number advisory locks: (REVIEW_LOCK_SPACE, a hash of the job's
# identity). Two-number locks never clash with the one-number lock used by setup_database.
REVIEW_LOCK_SPACE = 1


class ReviewBusy(Exception):
    """Another process is working on this job's review right now."""

    def __str__(self) -> str:
        return f"the resume for {self.args[0]} is being worked on right now (probably by a search)"


@contextmanager
def claim_review(identity: str):
    """Hold this job's lock for the with block, or raise ReviewBusy at once if someone else holds it.

    The lock belongs to a database connection, so if the process holding it dies (a crash,
    a redeploy), Postgres drops the connection and the lock with it: nothing stays locked.
    """
    with open_connection() as connection:
        connection.autocommit = True  # hold the lock without keeping a transaction open for minutes
        got_it = connection.execute("SELECT pg_try_advisory_lock(%s::int, hashtext(%s))",
                                    (REVIEW_LOCK_SPACE, identity)).fetchone()[0]
        if not got_it:
            raise ReviewBusy(identity)
        yield  # released when the connection closes at the end of the with block


def should_draft(assessment: Assessment) -> bool:
    """Draft a resume only for jobs worth applying to that you are allowed to take."""
    return assessment.verdict in ("apply", "maybe") and assessment.eligibility != "no"


def set_status_in_db(identity: str, status: str) -> None:
    with open_connection() as connection:
        update_posting_status(connection=connection, identity=identity, status=status)


def make_review_context(model, evidence: list[EvidenceItem], contact: Contact | None = None) -> ReviewContext:
    """The real tools: Telegram for showing drafts, the postings table for statuses."""
    return ReviewContext(model=model, evidence=evidence, contact=contact or load_contact(),
                         resume_dir=DEFAULT_RESUME_DIR, send_review=send_review, set_status=set_status_in_db)


def _start(context: ReviewContext, posting: Posting, assessment: Assessment) -> None:
    with open_postgres_checkpointer() as checkpointer:
        # Start clean: drop any earlier run for this posting (e.g. after you reset the postings table).
        checkpointer.delete_thread(posting.identity)
        build_review_graph(checkpointer).invoke(
            start_state(posting, assessment), thread_config(posting.identity), context=context)


def _continue(context: ReviewContext, identity: str) -> None:
    with open_postgres_checkpointer() as checkpointer:
        build_review_graph(checkpointer).invoke(None, thread_config(identity), context=context)


def start_review(context: ReviewContext, posting: Posting, assessment: Assessment) -> None:
    """Draft v1, send it for review and pause. Takes a few minutes (model calls).

    Starts over even if the job already has a review: pasting a job again redoes it.
    """
    with claim_review(posting.identity):
        _start(context, posting, assessment)


def answer_review(context: ReviewContext, identity: str, action: str, feedback: str | None = None) -> None:
    """Resume a paused run with your answer. "revise" drafts and sends the next version (a few minutes)."""
    with claim_review(identity), open_postgres_checkpointer() as checkpointer:
        build_review_graph(checkpointer).invoke(
            Command(resume={"action": action, "feedback": feedback}), thread_config(identity), context=context)


def retry_review(context: ReviewContext, identity: str) -> None:
    """Continue a run that stopped with an error (e.g. a model timeout), from the step that failed."""
    with claim_review(identity):
        _continue(context, identity)


def next_step(identity: str) -> tuple[str, ...] | None:
    """Where the job's saved review run stands: None if there is no run, () if it has finished,
    ("review",) if it is waiting for you, ("draft",) or ("send_for_review",) if it was cut off."""
    with open_postgres_checkpointer() as checkpointer:
        snapshot = build_review_graph(checkpointer).get_state(thread_config(identity))
    return snapshot.next if snapshot.values else None


def needs_finishing(status: str, step: tuple[str, ...] | None) -> bool:
    """Was this job's review interrupted (a crash, a redeploy) before its buttons reached you?

    status is the postings table's status; step comes from next_step().
    - "assessed" (worth applying): no review was sent yet. Unfinished if the run never started
      (None) or was cut off before its buttons were sent ("draft" or "send_for_review").
    - "awaiting_review": a review was sent. Unfinished only if a revision was cut off.
    Either way, a run waiting for you (("review",)) or finished (()) needs nothing.
    """
    return status in ("assessed", "awaiting_review") and step not in (("review",), ())


def finish_review(context: ReviewContext, posting: Posting, assessment: Assessment, status: str) -> bool:
    """Finish an interrupted review: start it if it never started, else continue from the step
    that was cut off. Returns False if, once locked, there turned out to be nothing to do
    (another process finished it in the meantime). Raises ReviewBusy if it is being worked on.
    """
    with claim_review(posting.identity):
        step = next_step(posting.identity)            # check again now that nobody else can change it
        if not needs_finishing(status, step):
            return False
        if step is None:
            _start(context, posting, assessment)      # never started (or cut off before its first save)
        else:
            _continue(context, posting.identity)      # from the step that was cut off; your feedback is in the saved state
        return True


def waiting_review(identity: str) -> dict | None:
    """The run's saved state if it is paused waiting for your answer, otherwise None."""
    with open_postgres_checkpointer() as checkpointer:
        snapshot = build_review_graph(checkpointer).get_state(thread_config(identity))
    return snapshot.values if snapshot.next == ("review",) else None
