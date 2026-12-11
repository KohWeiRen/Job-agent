"""The per-job review workflow: draft a resume, wait for your answer, then approve, decline or revise.

    START → draft → send_for_review → review ─approve─→ approve → END
              ▲                         │   └─decline─→ decline → END
              └──────── revise ─────────┘

One graph run ("thread") per job posting, with thread_id = posting.identity.
The run pauses in `review` (interrupt) and is saved by the checkpointer, so a different
program (the Telegram bot) can resume it hours later with Command(resume=answer).
"""

from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Literal, TypedDict

from langchain_core.language_models import BaseChatModel
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.runtime import Runtime
from langgraph.types import interrupt
from pydantic import BaseModel, ConfigDict

from ..profile.evidenceSchema import EvidenceItem
from .assessment import Assessment
from .postings import Posting
from .resume import Contact, ResumeDraft, draft_one_page_resume, save_resume


class ReviewState(TypedDict):
    """What the graph remembers between pauses. The checkpointer saves it, so it holds plain data only."""
    identity: str
    posting: dict              # Posting.model_dump(mode="json")
    assessment: dict           # Assessment.model_dump(mode="json")
    version: int               # 0 before the first draft, then 1, 2, ...
    draft: dict | None         # the latest ResumeDraft.model_dump()
    pdf_path: str | None       # the latest PDF
    feedback: str | None       # your "request changes" text, used by the next draft
    last_feedback: str | None  # the feedback the latest draft was made with, shown with that draft
    decision: str | None       # your latest answer: "approve", "decline" or "revise"


@dataclass
class ReviewContext:
    """The tools the nodes use. Passed in on every invoke and never saved."""
    model: BaseChatModel
    evidence: list[EvidenceItem]
    contact: Contact
    resume_dir: Path
    # (identity, version, pdf_path, posting, assessment, feedback): show you the job details and the draft
    send_review: Callable[[str, int, str, Posting, Assessment, str | None], None]
    set_status: Callable[[str, str], None]          # (identity, status): update postings.status


class ReviewAnswer(BaseModel):
    """What the bot sends when it resumes a paused run."""
    model_config = ConfigDict(extra="forbid")
    action: Literal["approve", "decline", "revise"]
    feedback: str | None = None


def start_state(posting: Posting, assessment: Assessment) -> ReviewState:
    """The input for a new run, before any draft exists."""
    return {
        "identity": posting.identity,
        "posting": posting.model_dump(mode="json"),
        "assessment": assessment.model_dump(mode="json"),
        "version": 0,
        "draft": None,
        "pdf_path": None,
        "feedback": None,
        "last_feedback": None,
        "decision": None,
    }


def thread_config(identity: str) -> dict:
    """Which saved run to start or resume: one per posting."""
    return {"configurable": {"thread_id": identity}}


# ---- nodes: each takes the state and returns only the keys it changed ----

def draft_node(state: ReviewState, runtime: Runtime[ReviewContext]) -> dict:
    """Write the next version of the resume, using your feedback and the previous draft if there are any."""
    ctx = runtime.context
    posting = Posting.model_validate(state["posting"])
    assessment = Assessment.model_validate(state["assessment"])
    previous = ResumeDraft.model_validate(state["draft"]) if state["draft"] else None

    draft, markdown_text, _pages, scale = draft_one_page_resume(
        ctx.model, posting, assessment, ctx.evidence, ctx.contact,
        feedback=state["feedback"], previous_draft=previous)

    version = state["version"] + 1
    _md_path, pdf_path = save_resume(markdown_text, ctx.resume_dir, f"{state['identity']}-v{version}", scale)
    return {
        "version": version,
        "draft": draft.model_dump(),
        "pdf_path": str(pdf_path),
        "feedback": None,                       # used up: the next revision needs new feedback
        "last_feedback": state["feedback"],     # remembered so the draft can be shown with it
    }


def send_for_review_node(state: ReviewState, runtime: Runtime[ReviewContext]) -> dict:
    """Show you the draft. Kept out of review_node, because that node runs again on resume."""
    runtime.context.send_review(
        state["identity"], state["version"], state["pdf_path"],
        Posting.model_validate(state["posting"]), Assessment.model_validate(state["assessment"]),
        state.get("last_feedback"))  # .get: runs saved before this key existed don't have it
    runtime.context.set_status(state["identity"], "awaiting_review")
    return {}


def review_node(state: ReviewState) -> dict:
    """Pause until you answer.

    First run: interrupt() stops the graph here and the checkpointer saves it.
    On resume: this node starts again from the top and interrupt() returns your answer.
    So nothing with a side effect may come before interrupt().
    """
    answer = ReviewAnswer.model_validate(
        interrupt({"identity": state["identity"], "version": state["version"]}))
    return {"decision": answer.action, "feedback": answer.feedback}


def approve_node(state: ReviewState, runtime: Runtime[ReviewContext]) -> dict:
    runtime.context.set_status(state["identity"], "approved")
    return {}


def decline_node(state: ReviewState, runtime: Runtime[ReviewContext]) -> dict:
    runtime.context.set_status(state["identity"], "declined")
    return {}


def route_after_review(state: ReviewState) -> str:
    """Pick the next node from your answer."""
    return {"approve": "approve", "decline": "decline", "revise": "draft"}[state["decision"]]


def build_review_graph(checkpointer: BaseCheckpointSaver) -> CompiledStateGraph:
    """Wire the nodes together. A checkpointer is required: interrupt() needs somewhere to save the run."""
    builder = StateGraph(ReviewState, context_schema=ReviewContext)

    builder.add_node("draft", draft_node)
    builder.add_node("send_for_review", send_for_review_node)
    builder.add_node("review", review_node)
    builder.add_node("approve", approve_node)
    builder.add_node("decline", decline_node)

    builder.add_edge(START, "draft")
    builder.add_edge("draft", "send_for_review")
    builder.add_edge("send_for_review", "review")
    builder.add_conditional_edges("review", route_after_review, ["draft", "approve", "decline"])
    builder.add_edge("approve", END)
    builder.add_edge("decline", END)

    return builder.compile(checkpointer=checkpointer)
