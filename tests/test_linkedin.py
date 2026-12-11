"""LinkedIn importer tests. Synthetic data only, no model server needed."""

import pymupdf
import pytest

from lang_agent.profile.evidenceSchema import (
    EducationEvidenceItem,
    EducationFields,
    ExperienceEvidenceItem,
    ExperienceFields,
    YearMonth,
)
from lang_agent.profile.sources.linkedin import (
    LinkedInExtraction,
    create_linkedin_objects,
    make_id,
    to_evidence_items,
)

SAMPLE = LinkedInExtraction(
    experience=[
        ExperienceFields(
            company="Example Robotics Pte. Ltd.",
            role="Software Engineer Intern",
            start_date=YearMonth(year=2025, month=5),
            end_date="present",
            achievements=["Built a test harness in Python"],
        ),
        ExperienceFields(
            company="Acme",
            role="Intern",
            start_date=YearMonth(year=2016, month=10),
            end_date=YearMonth(year=2017, month=2),
        ),
    ],
    education=[
        EducationFields(
            institution="Example University",
            degree="Bachelor of Science",
            field_of_study="Computer Science",
            start_date=YearMonth(year=2022, month=8),
            end_date=YearMonth(year=2026, month=5),
        ),
        EducationFields(
            institution="Example Secondary School",
            start_date=YearMonth(year=2009),
            end_date=YearMonth(year=2013),
        ),
    ],
)


class FakeModel:
    """Stands in for a chat model: returns a fixed extraction and records the prompt."""

    def __init__(self, result):
        self.result = result
        self.messages = None

    def with_structured_output(self, schema, **kwargs):
        assert schema is LinkedInExtraction
        return self

    def invoke(self, messages):
        self.messages = messages
        return self.result


def test_make_id_lowercases_and_joins_words():
    start = YearMonth(year=2026, month=6)
    assert (
        make_id("experience", "AI Solution Pte. Ltd.", "Applied AI engineer", start)
        == "linkedin-experience-ai-solution-pte.-ltd.-applied-ai-engineer-2026-06"
    )
    assert make_id("education", "Example  secondary\xa0school", None, YearMonth(year=2009)) == (
        "linkedin-education-example-secondary-school-2009"
    )


def test_to_evidence_items_adds_ids():
    items = to_evidence_items(SAMPLE)

    assert [type(item) for item in items] == [
        ExperienceEvidenceItem,
        ExperienceEvidenceItem,
        EducationEvidenceItem,
        EducationEvidenceItem,
    ]
    assert items[0].id == "linkedin-experience-example-robotics-pte.-ltd.-software-engineer-intern-2025-05"
    assert items[0].end_date == "present"
    assert items[1].achievements == []
    assert items[3].id == "linkedin-education-example-secondary-school-2009"
    assert items[3].degree is None


def test_duplicate_ids_are_rejected():
    twice = LinkedInExtraction(experience=[SAMPLE.experience[1], SAMPLE.experience[1]])
    with pytest.raises(ValueError, match="duplicate"):
        to_evidence_items(twice)


def test_create_linkedin_objects_sends_pdf_text_to_the_model(tmp_path):
    pdf_path = tmp_path / "profile.pdf"
    with pymupdf.open() as doc:
        doc.new_page().insert_text((72, 72), "Experience\nExample Robotics")
        doc.save(pdf_path)

    model = FakeModel(SAMPLE.model_dump())  # a dict, as some providers return
    items = create_linkedin_objects(model, pdf_path)

    assert len(items) == 4
    system, human = model.messages
    assert "Experience" in system.content
    assert "Example Robotics" in human.content
