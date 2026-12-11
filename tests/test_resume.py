"""Resume tests. The model is faked and the data is synthetic, so nothing leaves the machine."""

import pytest

from lang_agent.jobs.assessment import Assessment
from lang_agent.jobs.postings import Posting
from lang_agent.jobs.resume import (
    Contact,
    ResumeDraft,
    check_evidence_ids,
    draft_one_page_resume,
    draft_resume,
    best_scale,
    measure_pages,
    scaled_css,
    save_resume,
    to_markdown,
)
from lang_agent.profile.evidenceSchema import ProjectEvidenceItem


class FakeModel:
    """Stands in for a chat model: returns a fixed draft and records the prompt."""

    def __init__(self, result):
        self.result = result
        self.messages = None

    def with_structured_output(self, schema, **kwargs):
        assert schema is ResumeDraft
        return self

    def invoke(self, messages):
        self.messages = messages
        return self.result


POSTING = Posting(
    source="greenhouse",
    external_id="101",
    company="Acme",
    title="Junior Software Engineer",
    url="https://example.com/jobs/101",
    location="Singapore",
    description="Build internal tools in Python. 0-2 years of experience.",
)

EVIDENCE = [
    ProjectEvidenceItem(
        id="doc-001",
        name="Chat bot",
        description="A retrieval-augmented chat bot written in Python.",
        project_url="https://example.com/chat-bot",
    ),
]

ASSESSMENT = Assessment(
    eligibility="yes",
    eligibility_reason="The job is based in Singapore.",
    score=8,
    verdict="apply",
    reasons=["Python project matches the role."],
    evidence_ids=["doc-001"],
    gaps=["SQL"],
)

DRAFT = ResumeDraft.model_validate({
    "summary": "Graduate who builds Python tools.",
    "skills": [
        {"category": "Languages", "skills": ["Python", "C++"]},
        {"category": "Tools", "skills": ["Git", "Docker"]},
    ],
    "experiences": [
        {"heading": "Example Corp", "subtitle": "Software Intern", "dates": "May 2025 – Apr 2026",
         "points": [{"text": "Built a test runner.", "evidence_ids": ["doc-001"]}]},
    ],
    "projects": [
        {"heading": "Chat bot", "subtitle": "Personal project · Python", "dates": "2026",
         "points": [{"text": "Answers questions with citations.", "evidence_ids": ["doc-001"]}]},
    ],
    "education": [
        {"heading": "Example Institute", "subtitle": "BSc Computer Science", "dates": "2022 – 2026", "points": []},
    ],
})

CONTACT = Contact(
    name="Jane Tan",
    phone_number="+65 0000 0000",
    email="jane@example.com",
    linkedin_url="https://www.linkedin.com/in/example/",
    github_url="https://github.com/example",
    headline="Singapore Citizen",
)


def test_draft_resume_sends_posting_evidence_and_assessment():
    model = FakeModel(DRAFT.model_dump())

    result = draft_resume(model, POSTING, ASSESSMENT, EVIDENCE)

    assert result == DRAFT
    system, human = model.messages
    assert "resume writer" in system.content           # the SKILL.md was sent
    assert "Junior Software Engineer" in human.content  # the posting
    assert "doc-001" in human.content                   # the evidence
    assert "SQL" in human.content                       # the assessment's gaps
    assert "Feedback" not in human.content              # no feedback on a first draft


def test_draft_resume_adds_feedback_when_given():
    model = FakeModel(DRAFT.model_dump())

    draft_resume(model, POSTING, ASSESSMENT, EVIDENCE, feedback="Shorten the summary.")

    assert "Shorten the summary." in model.messages[1].content


def test_check_evidence_ids_accepts_known_ids():
    check_evidence_ids(DRAFT, EVIDENCE)  # does not raise


def test_check_evidence_ids_rejects_invented_ids():
    invented = DRAFT.model_copy(deep=True)
    invented.projects[0].points[0].evidence_ids = ["doc-999"]

    with pytest.raises(ValueError, match="doc-999"):
        check_evidence_ids(invented, EVIDENCE)


def test_to_markdown_follows_the_template():
    text = to_markdown(DRAFT, CONTACT)

    assert text.startswith("# JANE TAN")
    assert "Singapore Citizen | +65 0000 0000 | jane@example.com" in text
    assert "linkedin.com/in/example | github.com/example" in text
    for title in ("## SUMMARY", "## SKILLS", "## EXPERIENCE", "## PROJECTS", "## EDUCATION"):
        assert title in text
    assert "| **Languages** | Python, C++ |\n|:--|:--|\n| **Tools** | Git, Docker |" in text
    assert "| **Example Corp** | May 2025 – Apr 2026 |\n|:--|--:|" in text
    assert "*Software Intern*" in text
    assert "- Built a test runner." in text
    assert "doc-001" not in text  # evidence ids are for checking, not for printing


def test_to_markdown_escapes_pipes_in_table_cells():
    piped = DRAFT.model_copy(deep=True)
    piped.experiences[0].heading = "Example | Corp"

    assert "| **Example \\| Corp** |" in to_markdown(piped, CONTACT)


def test_save_resume_writes_markdown_and_pdf(tmp_path):
    md_path, pdf_path = save_resume(to_markdown(DRAFT, CONTACT), tmp_path, "greenhouse:101-v1")

    assert md_path.name == "greenhouse_101-v1.md"  # ':' is replaced for Windows
    assert md_path.read_text(encoding="utf-8").startswith("# JANE TAN")
    assert pdf_path.read_bytes().startswith(b"%PDF")


def test_draft_resume_shows_the_previous_draft_when_revising():
    model = FakeModel(DRAFT.model_dump())

    draft_resume(model, POSTING, ASSESSMENT, EVIDENCE, feedback="Shorter.", previous_draft=DRAFT)

    message = model.messages[1].content
    assert "Previous draft:" in message
    assert "Graduate who builds Python tools." in message  # the old summary is shown


# A draft with far too many points: it fills about two pages.
_long = DRAFT.model_dump()
_long["experiences"][0]["points"] = [
    {"text": f"Built test tool number {n} for the hardware lab.", "evidence_ids": ["doc-001"]}
    for n in range(60)
]
LONG_DRAFT = ResumeDraft.model_validate(_long)


class SequenceModel:
    """Returns the given drafts one after another and records every prompt."""

    def __init__(self, *results):
        self.results = list(results)
        self.calls = []

    def with_structured_output(self, schema, **kwargs):
        return self

    def invoke(self, messages):
        self.calls.append(messages)
        return self.results.pop(0)


def test_measure_pages():
    assert measure_pages(to_markdown(DRAFT, CONTACT)) < 1
    assert measure_pages(to_markdown(LONG_DRAFT, CONTACT)) > 1


def test_scaled_css_multiplies_every_size():
    assert "font-size: 8pt" in scaled_css(1.0).replace("8.00pt", "8pt")
    assert "font-size: 10.00pt" in scaled_css(1.25)       # body 8pt x 1.25


def test_short_resume_gets_bigger_text_but_still_fits():
    markdown_text = to_markdown(DRAFT, CONTACT)
    scale, filled = best_scale(markdown_text)
    assert scale > 1.0                                  # the short test draft is enlarged
    assert filled <= 0.97                               # and still fits on the page
    assert filled > measure_pages(markdown_text, 1.0)   # bigger text fills more of the page


def test_too_long_resume_stays_at_the_smallest_size():
    scale, filled = best_scale(to_markdown(LONG_DRAFT, CONTACT))
    assert scale == 1.0 and filled > 1


def test_one_page_draft_is_accepted_first_time():
    model = SequenceModel(DRAFT.model_dump())

    draft, _, pages, _scale = draft_one_page_resume(model, POSTING, ASSESSMENT, EVIDENCE, CONTACT)

    assert draft == DRAFT and pages < 1
    assert len(model.calls) == 1


def test_too_long_draft_is_redrafted_with_page_feedback():
    model = SequenceModel(LONG_DRAFT.model_dump(), DRAFT.model_dump())

    draft, markdown_text, pages, _scale = draft_one_page_resume(
        model, POSTING, ASSESSMENT, EVIDENCE, CONTACT, feedback="Mention SQL first.")

    assert draft == DRAFT and pages < 1
    assert markdown_text.startswith("# JANE TAN")
    retry_message = model.calls[1][1].content
    assert "must fit on one page" in retry_message
    assert "Mention SQL first." in retry_message                 # your own feedback is kept
    assert "Built test tool number 59" in retry_message          # the long draft is shown


def test_gives_up_after_max_retries_and_keeps_the_shortest():
    model = SequenceModel(LONG_DRAFT.model_dump(), LONG_DRAFT.model_dump())

    draft, _, pages, _scale = draft_one_page_resume(
        model, POSTING, ASSESSMENT, EVIDENCE, CONTACT, max_retries=1)

    assert len(model.calls) == 2  # first try + 1 retry, then stop
    assert draft == LONG_DRAFT and pages > 1
