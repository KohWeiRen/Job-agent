"""Start, answer and check review runs. Used by the monitor (to start) and the bot (to answer).

Each function opens its own Postgres checkpointer and closes it again, so separate programs
and threads never share a database connection. The checkpointer is where a paused run lives
between "the draft was sent" and "you tapped a button".
"""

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
# The monitor drafts at most this many resumes per run, best scores first, so a big run
# (for example right after resetting the database) does not flood you with drafts.
DRAFT_WORKERS = 2  # resumes drafted at the same time in a monitor run: the rate limit on drafting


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


def start_review(context: ReviewContext, posting: Posting, assessment: Assessment) -> None:
    """Draft v1, send it for review and pause. Takes a few minutes (model calls)."""
    with open_postgres_checkpointer() as checkpointer:
        # Start clean: drop any earlier run for this posting (e.g. after you reset the postings table).
        checkpointer.delete_thread(posting.identity)
        build_review_graph(checkpointer).invoke(
            start_state(posting, assessment), thread_config(posting.identity), context=context)


def answer_review(context: ReviewContext, identity: str, action: str, feedback: str | None = None) -> None:
    """Resume a paused run with your answer. "revise" drafts and sends the next version (a few minutes)."""
    with open_postgres_checkpointer() as checkpointer:
        build_review_graph(checkpointer).invoke(
            Command(resume={"action": action, "feedback": feedback}), thread_config(identity), context=context)


def retry_review(context: ReviewContext, identity: str) -> None:
    """Continue a run that stopped with an error (e.g. a model timeout), from the step that failed."""
    with open_postgres_checkpointer() as checkpointer:
        build_review_graph(checkpointer).invoke(None, thread_config(identity), context=context)


def waiting_review(identity: str) -> dict | None:
    """The run's saved state if it is paused waiting for your answer, otherwise None."""
    with open_postgres_checkpointer() as checkpointer:
        snapshot = build_review_graph(checkpointer).get_state(thread_config(identity))
    return snapshot.values if snapshot.next == ("review",) else None
