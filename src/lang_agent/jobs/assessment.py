from pydantic import Field, BaseModel, ConfigDict
from typing import Literal
import json
from ..infrastructure.config import DEFAULT_SKILL_DIR
from .postings import Posting
from ..profile.evidenceSchema import EvidenceItem

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import HumanMessage, SystemMessage

from concurrent.futures import ThreadPoolExecutor

class Assessment(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    # Eligibility comes first, so the model decides it before it scores.
    eligibility: Literal["yes", "no", "unclear"]  # can a Singapore citizen legally take this job?
    eligibility_reason: str
    score: int = Field(ge=1, le=10)
    verdict: Literal["apply", "maybe", "skip"]
    reasons: list[str]
    evidence_ids: list[str]
    gaps: list[str]

assessment_skill_path = DEFAULT_SKILL_DIR / "assess-job" / "SKILL.md"

def assess(model: BaseChatModel, posting: Posting, evidences: list[EvidenceItem]) -> Assessment:
    """Ask the model how well the evidence fits the posting."""
    with open(assessment_skill_path, "r", encoding="utf-8") as f:
        SYSTEM_PROMPT = f.read()
    
    evaluator = model.with_structured_output(Assessment)
    evidence_json = json.dumps([e.model_dump(mode="json") for e in evidences], indent=2)
    message = (
        f"Job posting\nTitle: {posting.title}\nCompany: {posting.company}\n"
        f"Location: {posting.location}\n\n{posting.description}\n\n"
        f"Candidate evidence (cite these ids):\n{evidence_json}"
    )
    
    result = evaluator.invoke([SystemMessage(SYSTEM_PROMPT), HumanMessage(message)])
    
    validated = Assessment.model_validate(result)
    return validated

def _try_assess(model, posting, evidences):
    """Call assess and passes the posting through"""
    try: 
        print(f"Assessing {posting.title} from {posting.company}")
        return posting, assess(model=model, posting=posting, evidences=evidences)
    except Exception as e:
        print(f"Could not assess {posting.identity}: {e}")
        return posting, None
    
def batch_assess(model, postings: list[Posting], evidences: list[EvidenceItem], workers: int=5):
    with ThreadPoolExecutor(max_workers=workers) as pool:
        yield from pool.map(lambda p: _try_assess(model=model, posting=p, evidences=evidences), postings)