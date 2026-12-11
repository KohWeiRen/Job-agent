"""Import a LinkedIn "Save to PDF" export as experience and education evidence.

    PDF text -> model fills ExperienceFields / EducationFields -> Python adds an id

The importer runs outside LangGraph. Callers pass the chat model in, normally
``create_chat_model()``. The PDF text is sent to that model's provider.
"""

from pathlib import Path

import pymupdf
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import BaseModel, Field

from ...infrastructure.config import DEFAULT_EVIDENCE_DIR
from ...infrastructure.environment import get_env_variable
from ..evidenceSchema import (
    EducationEvidenceItem,
    EducationFields,
    EvidenceItem,
    ExperienceEvidenceItem,
    ExperienceFields,
    YearMonth,
)

linkedin_profile_path = DEFAULT_EVIDENCE_DIR / f"{get_env_variable("USER_PROFILE", "unknown")}.pdf" # the profile downloaded from linkedin manually by user
saved_linkedin_profile_path = DEFAULT_EVIDENCE_DIR / f"linkedin_{get_env_variable("USER_PROFILE", "unknown")}.json"

class LinkedInExtraction(BaseModel):
    """What the model returns: every role and school, without ids."""

    experience: list[ExperienceFields] = Field(default_factory=list)
    education: list[EducationFields] = Field(default_factory=list)


EXTRACTION_PROMPT = """\
You extract facts from the text of a LinkedIn profile exported as PDF.

Fill in one entry per role in the Experience section and one per school in the Education section.
- Copy names, titles and bullet points verbatim. Do not summarise, correct or add anything.
- When several roles sit under one company, make one entry per role with that company name.
- Dates are numbers: "August 2022" is year 2022, month 8. When only a year is shown,
  leave month null. A role or course that is ongoing ("Present") has end_date "present".
- Ignore durations such as "(7 months)", page markers such as "Page 1 of 3",
  contact details, skills, and the summary.
- Use null for an optional field the text does not show. Never guess.
"""


def extract_text_from_pdf(pdf_path: str | Path) -> str:
    """Extract text from a PDF file using PyMuPDF."""
    with pymupdf.open(pdf_path) as doc:
        return "".join(page.get_text() for page in doc)


def extract_linkedin(model: BaseChatModel, profile_text: str) -> LinkedInExtraction:
    """Ask the model to fill ``LinkedInExtraction`` from the profile text."""
    # If a provider rejects the default json_schema response format,
    # pass method="function_calling" to with_structured_output instead.
    extractor = model.with_structured_output(LinkedInExtraction)
    result = extractor.invoke([SystemMessage(EXTRACTION_PROMPT), HumanMessage(profile_text)])
    return LinkedInExtraction.model_validate(result)  # some providers hand back a dict


def make_id(kind: str, name: str, detail: str | None, start: YearMonth) -> str:
    """e.g. linkedin-experience-acme-pte.-ltd.-software-engineer-2026-06"""
    date = f"{start.year}" if start.month is None else f"{start.year}-{start.month:02d}"
    parts = ["linkedin", kind, name, detail, date]
    return "-".join("-".join(part.lower().split()) for part in parts if part)


def to_evidence_items(extraction: LinkedInExtraction) -> list[EvidenceItem]:
    """Add an id to each extracted entry."""
    items: list[EvidenceItem] = [
        ExperienceEvidenceItem(id=make_id("experience", e.company, e.role, e.start_date), **e.model_dump())
        for e in extraction.experience
    ]
    items += [
        EducationEvidenceItem(id=make_id("education", e.institution, e.degree, e.start_date), **e.model_dump())
        for e in extraction.education
    ]

    ids = [item.id for item in items]
    duplicates = sorted({i for i in ids if ids.count(i) > 1})
    if duplicates:
        raise ValueError(f"LinkedIn import produced duplicate evidence IDs: {duplicates}")
    return items


def create_linkedin_objects(model: BaseChatModel, pdf_path: str | Path = linkedin_profile_path) -> list[EvidenceItem]:
    """Read a LinkedIn PDF export and return validated evidence records."""
    profile_text = extract_text_from_pdf(pdf_path)
    return to_evidence_items(extract_linkedin(model, profile_text))
