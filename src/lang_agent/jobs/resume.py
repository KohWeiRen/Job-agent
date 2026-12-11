import io
import json
import re
from pathlib import Path

import pymupdf
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import HumanMessage, SystemMessage
from markdown_pdf import MarkdownPdf, Section
from pydantic import BaseModel, ConfigDict, Field

from ..infrastructure.config import DEFAULT_EVIDENCE_DIR, DEFAULT_SKILL_DIR
from ..profile.evidenceSchema import EvidenceItem
from .assessment import Assessment
from .postings import Posting

DRAFT_RESUME_SKILL_PATH = DEFAULT_SKILL_DIR / "tailor-resume" / "SKILL.md"
RESUME_CSS_PATH = DEFAULT_SKILL_DIR / "tailor-resume" / "assets" / "resume.css"
CONTACT_PATH = DEFAULT_EVIDENCE_DIR / "contact.json"
MAX_PAGE_RETRIES = 2  # redrafts allowed when a draft is longer than one page
# Page margins in points (72 pt = 1 inch): left, top, then right and bottom as negative offsets.
# markdown-pdf's default is 36 pt (half an inch) on every side.
PAGE_MARGINS = (30, 24, -30, -24)
# resume.css holds the SMALLEST layout (8pt text). After drafting, every size in the CSS is
# multiplied by each of these in turn, largest first, and the largest one that still fits on
# one page is used: a short resume gets bigger text and spacing, a long one stays compact.
SIZE_SCALES = (1.35, 1.3, 1.25, 1.2, 1.15, 1.1, 1.05, 1.0)  # 1.35 x 8pt = 10.8pt text
TARGET_FILL = 0.97  # "fits" means the text ends above 97% of the page height, leaving a small bottom gap


class ResumeBase(BaseModel):
    """Base class for all resume objects"""
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

class ResumePoint(ResumeBase):
    """A single bullet point and its evidences to make sure the point is substantiated"""
    text: str = Field(min_length=1)
    evidence_ids: list[str]

class SkillGroup(ResumeBase):
    category: str = Field(min_length=1)
    skills: list[str]

class ResumeBlock(ResumeBase):
    """Represent a block for a singular experience, education or any information to put on a resume"""
    heading: str = Field(min_length=1)
    subtitle: str | None = None
    dates: str | None = None
    points: list[ResumePoint]

class ResumeDraft(ResumeBase):
    """
    A single resume drafted based on evidence. Separated by sections with each section holding multiple blocks representing
    information pertinent to a job posting
    """
    summary: str = Field(min_length=1)
    skills: list[SkillGroup]
    experiences: list[ResumeBlock]
    projects: list[ResumeBlock]
    education: list[ResumeBlock]

class Contact(ResumeBase):
    """The applicant's own details. Read from evidence/contact.json and never sent to the model."""
    name: str = Field(min_length=1)
    phone_number: str
    email: str
    github_url: str | None = None
    linkedin_url: str | None = None
    headline: str | None = None  # optional, e.g. "Singapore Citizen | Available January 2027"


def load_contact(path: Path = CONTACT_PATH) -> Contact:
    with open(path, "r", encoding="utf-8") as f:
        return Contact.model_validate(json.load(f))


def draft_resume(model: BaseChatModel,
                 posting: Posting,
                 assessment: Assessment,
                 evidences: list[EvidenceItem],
                 feedback: str | None = None,
                 previous_draft: ResumeDraft | None = None) -> ResumeDraft:
    with open(DRAFT_RESUME_SKILL_PATH, "r", encoding="utf-8") as f:
        system_prompt = f.read()

    drafter = model.with_structured_output(ResumeDraft)
    evidence_json = json.dumps([e.model_dump(mode="json") for e in evidences], indent=2)
    message = (
            f"Job posting\nTitle: {posting.title}\nCompany: {posting.company}\n"
            f"Location: {posting.location}\n\n{posting.description}\n\n"
            f"Candidate evidence (cite these ids):\n{evidence_json}\n\n"
            f"Assessment:\n{assessment.model_dump_json(indent=2)}"
        )
    # The model has no memory between calls: to revise a draft it must be shown that draft.
    if previous_draft:
        message += f"\n\nPrevious draft:\n{previous_draft.model_dump_json(indent=2)}"
    if feedback:
        message += f"\n\nFeedback on the previous draft:\n{feedback}"

    result = drafter.invoke([SystemMessage(system_prompt), HumanMessage(message)])

    validated = ResumeDraft.model_validate(result)
    return validated


def check_evidence_ids(draft: ResumeDraft, evidences: list[EvidenceItem]) -> None:
    """Raise ValueError if any point cites an evidence id that does not exist."""
    evidence_id_list = [evidence.id for evidence in evidences]

    unknown_evidence = []
    for block in draft.experiences + draft.projects + draft.education:
        for point in block.points:
            for evidence_id in point.evidence_ids:
                if evidence_id not in evidence_id_list:
                    unknown_evidence.append(evidence_id)

    if unknown_evidence:
        raise ValueError(f"Unknown evidence ids used to substantiate points: {unknown_evidence}")


def _cell(text: str) -> str:
    """Make text safe inside a Markdown table cell: a '|' would otherwise start a new column."""
    return text.replace("|", "\\|")


def _short_url(url: str) -> str:
    """'https://www.linkedin.com/in/example/' -> 'linkedin.com/in/example'."""
    return url.removeprefix("https://").removeprefix("http://").removeprefix("www.").rstrip("/")


def _block_to_markdown(block: ResumeBlock) -> list[str]:
    """One experience, project or school, in the block shape of assets/template.md."""
    lines = [
        f"| **{_cell(block.heading)}** | {_cell(block.dates or '')} |",
        "|:--|--:|",
        "",
    ]
    if block.subtitle:
        lines += [f"*{block.subtitle}*", ""]
    for point in block.points:
        lines.append(f"- {point.text}")
    lines.append("")
    return lines


def to_markdown(draft: ResumeDraft, contact: Contact) -> str:
    """Turn a draft into Markdown laid out like assets/template.md."""
    first_line = [contact.headline, contact.phone_number, contact.email]
    second_line = [contact.linkedin_url, contact.github_url]

    lines = [
        f"# {contact.name.upper()}",
        "",
        # Two trailing spaces force a line break inside the same paragraph.
        " | ".join(part for part in first_line if part) + "  ",
        " | ".join(_short_url(url) for url in second_line if url),
        "",
        "## SUMMARY",
        "",
        draft.summary,
        "",
    ]

    if draft.skills:
        lines += ["## SKILLS", "", '<div class="skills">', ""]
        for index, group in enumerate(draft.skills):
            lines.append(f"| **{_cell(group.category)}** | {_cell(', '.join(group.skills))} |")
            if index == 0:
                lines.append("|:--|:--|")  # a Markdown table needs this line after its first row
        lines += ["", "</div>", ""]

    for title, blocks in (("EXPERIENCE", draft.experiences),
                          ("PROJECTS", draft.projects),
                          ("EDUCATION", draft.education)):
        if not blocks:
            continue
        lines += [f"## {title}", ""]
        for block in blocks:
            lines += _block_to_markdown(block)

    return "\n".join(lines)


def scaled_css(scale: float = 1.0) -> str:
    """resume.css with every size in pt multiplied by scale (1.0 = the file as written).

    re.sub finds each number followed by "pt", e.g. "8pt" or "0.5pt", and calls
    the small function to write its scaled value back: at scale 1.25, "8pt" becomes "10pt".
    """
    css = RESUME_CSS_PATH.read_text(encoding="utf-8")
    return re.sub(r"(\d+(?:\.\d+)?)pt", lambda m: f"{float(m.group(1)) * scale:.2f}pt", css)


def _build_pdf(markdown_text: str, scale: float = 1.0) -> MarkdownPdf:
    """Lay out the Markdown as a PDF with the resume stylesheet (in memory, not saved yet)."""
    pdf = MarkdownPdf(toc_level=0)  # no table of contents / bookmarks
    pdf.add_section(Section(markdown_text, toc=False, borders=PAGE_MARGINS), user_css=scaled_css(scale))
    return pdf


def measure_pages(markdown_text: str, scale: float = 1.0) -> float:
    """How many pages the resume fills, e.g. 0.8 (fits) or 1.25 (a quarter page too long).

    Full pages count as 1 each; the last page counts by how far down its text reaches.
    """
    buffer = io.BytesIO()
    _build_pdf(markdown_text, scale).save_bytes(buffer)
    with pymupdf.open(stream=buffer.getvalue(), filetype="pdf") as document:
        last_page = document[-1]
        text_bottom = max((block[3] for block in last_page.get_text("blocks")), default=0)
        return document.page_count - 1 + text_bottom / last_page.rect.height


def best_scale(markdown_text: str) -> tuple[float, float]:
    """The largest text size that still fits on one page, and how much of the page it fills.

    Tries SIZE_SCALES from largest to smallest and stops at the first that fits.
    Each try is a local re-layout (no model call), well under a second.
    If even the smallest does not fit, returns the smallest.
    """
    for scale in SIZE_SCALES:
        pages = measure_pages(markdown_text, scale)
        if pages <= TARGET_FILL:
            return scale, pages
    return SIZE_SCALES[-1], pages


def draft_one_page_resume(model: BaseChatModel,
                          posting: Posting,
                          assessment: Assessment,
                          evidences: list[EvidenceItem],
                          contact: Contact,
                          feedback: str | None = None,
                          previous_draft: ResumeDraft | None = None,
                          max_retries: int = MAX_PAGE_RETRIES) -> tuple[ResumeDraft, str, float, float]:
    """Draft a resume, and redraft it with feedback while it is longer than one page.

    Returns the shortest draft, its Markdown, how many pages it fills, and the text size
    (scale) to print it at: the largest that keeps it on one page.
    Each attempt is one full model call, so this can take a few minutes.
    """
    best = None  # (draft, markdown_text, pages) of the shortest attempt so far
    page_feedback = None

    for attempt in range(max_retries + 1):
        combined_feedback = "\n\n".join(text for text in (feedback, page_feedback) if text) or None
        draft = draft_resume(model, posting, assessment, evidences,
                             feedback=combined_feedback, previous_draft=previous_draft)
        check_evidence_ids(draft, evidences)
        markdown_text = to_markdown(draft, contact)
        pages = measure_pages(markdown_text)  # at the smallest size: does it fit at all?
        print(f"resume attempt {attempt + 1}: {pages:.2f} pages at the smallest size")

        if best is None or pages <= best[2]:
            best = (draft, markdown_text, pages)
        if pages <= 1:
            break

        previous_draft = draft
        page_feedback = (
            f"This draft fills {pages:.2f} pages, but it must fit on one page. "
            f"Cut about {pages - 1:.0%} of a page. Remove the least relevant items first: "
            "old or unrelated roles, extra projects, and projects that repeat an experience. "
            "Keep the summary to 3 sentences and each skill category to one line."
        )

    draft, markdown_text, pages = best
    scale, filled = best_scale(markdown_text)
    print(f"resume text size: {scale:.2f}x, fills {filled:.2f} of the page")
    return draft, markdown_text, filled, scale


def save_resume(markdown_text: str, folder: Path, name: str, scale: float = 1.0) -> tuple[Path, Path]:
    """Write <name>.md and <name>.pdf (laid out at the given text scale) into folder and return both paths."""
    # Identities look like "greenhouse:123"; ':' is not allowed in Windows file names.
    safe_name = "".join(c if c.isalnum() or c in "-_" else "_" for c in name)
    folder.mkdir(parents=True, exist_ok=True)
    md_path = folder / f"{safe_name}.md"
    pdf_path = folder / f"{safe_name}.pdf"

    md_path.write_text(markdown_text, encoding="utf-8")
    _build_pdf(markdown_text, scale).save(pdf_path)

    return md_path, pdf_path
