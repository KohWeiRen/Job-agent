"""Assessment tests. The model is faked, so nothing leaves the machine."""

from lang_agent.delivery.telegram import format_text
from lang_agent.jobs.assessment import Assessment, assess
from lang_agent.jobs.postings import Posting
from lang_agent.profile.evidenceSchema import ProjectEvidenceItem


class FakeModel:
    """Stands in for a chat model: returns a fixed assessment and records the prompt."""

    def __init__(self, result):
        self.result = result
        self.messages = None

    def with_structured_output(self, schema, **kwargs):
        assert schema is Assessment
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
    description="Build internal tools in Python. 0-2 years of experience. SQL is a plus.",
)

EVIDENCE = [
    ProjectEvidenceItem(
        id="doc-001",
        name="Chat bot",
        description="A retrieval-augmented chat bot written in Python.",
        project_url="https://example.com/chat-bot",
    ),
]

SAMPLE = Assessment(
    eligibility="yes",
    eligibility_reason="The job is based in Singapore.",
    score=7,
    verdict="apply",
    reasons=["Python project experience matches the main requirement."],
    evidence_ids=["doc-001"],
    gaps=["No evidence of SQL."],
)


def test_assess_sends_posting_and_evidence():
    model = FakeModel(SAMPLE.model_dump())  # a dict, as some providers return

    result = assess(model, POSTING, EVIDENCE)

    assert result == SAMPLE
    system, human = model.messages
    assert "assessor" in system.content       # the SKILL.md prompt was loaded
    assert POSTING.title in human.content      # the posting reached the model
    assert "doc-001" in human.content          # the evidence ids reached the model
    assert "Singapore citizen" in system.content  # the eligibility rules are in the prompt


def test_alert_shows_eligibility():
    text = format_text(POSTING, SAMPLE)

    assert "Eligible from Singapore: yes (The job is based in Singapore.)" in text
