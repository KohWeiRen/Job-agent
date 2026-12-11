from typing import Literal
from datetime import date, datetime

from pydantic import BaseModel, ConfigDict, Field

class YearMonth(BaseModel):
    """A year with an optional month: some sources only give the year (e.g. "2014 - 2017")."""

    year: int = Field(ge=1950, le=datetime.now().year)
    month: int | None = Field(default=None, ge=1, le=12)

class EvidenceItem(BaseModel): # base class for evidence items
    """A profile fact or summary supplied by a local source."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    id: str = Field(min_length=1)
    
class ProjectEvidenceItem(EvidenceItem):
    """A profile fact or summary supplied by a local source about projects."""

    kind: Literal["project"] = "project"
    name: str = Field(min_length=1)
    description: str = Field(min_length=1)
    project_url: str = Field(min_length=1)
    dates: str | None = None  # e.g. "2025" or "2025 – 2026"; None when the source gives no dates
    readme: str | None = None  # the project's README as plain text (shortened); None if it has none

class CertificationEvidenceItem(EvidenceItem):
    """A profile fact or summary supplied by a local source about certifications."""

    kind: Literal["certification"] = "certification"
    name: str = Field(min_length=1)
    issuing_organization: str = Field(min_length=1)
    issue_date: date
    expiration_date: date | None = None

class ExperienceFields(BaseModel):
    """The facts of one role. A model can fill these in; the source adds the id."""

    company: str = Field(min_length=1)
    role: str = Field(min_length=1)
    achievements: list[str] = Field(default_factory=list)  # a role may have no description
    start_date: YearMonth
    end_date: YearMonth | Literal["present"]

class ExperienceEvidenceItem(ExperienceFields, EvidenceItem):
    """A profile fact or summary supplied by a local source about experience."""

    kind: Literal["experience"] = "experience"

class EducationFields(BaseModel):
    """The facts of one school. A model can fill these in; the source adds the id."""

    institution: str = Field(min_length=1)
    degree: str | None = Field(default=None, min_length=1)  # e.g. secondary school has none
    field_of_study: str | None = Field(default=None, min_length=1)
    start_date: YearMonth
    end_date: YearMonth | Literal["present"]

class EducationEvidenceItem(EducationFields, EvidenceItem):
    """A profile fact or summary supplied by a local source about education."""

    kind: Literal["education"] = "education"