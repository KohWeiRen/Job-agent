from lang_agent.jobs.preferences import passes_filter
from lang_agent.jobs.postings import Posting

POSTINGS = [
    Posting(source="Greenhouse",
            external_id="123456",
            company="abc-company",
            title="junior AI software engineer",
            description="Your role is to assist the principal engineer in creating a custom in house on premise AI stack that can support our business use case",
            url="https://greenhouse/abc-company?posting=101",
            location="Singapore"),
    Posting(source="Greenhouse",
            external_id="5468",
            company="xyz-company",
            title="senior / software developer",
            description="",
            url="https://greenhouse/xyz-company?posting=69",
            location="India"),
    Posting(source="Greenhouse",
            external_id="8947",
            company="xyz-company",
            title="senior / software developer",
            description="",
            url="https://greenhouse/xyz-company?posting=69",
            location="US-Remote"),
    Posting(source="Greenhouse",
            external_id="Abc-447",
            company="byd-company",
            title="software dveloper",
            description="Drive car vroom vroom",
            url="https://greenhouse/byd-company?posting=67",
            location="China"),
    Posting(source="Greenhouse",
            external_id="gu-6666",
            company="bbl-company",
            title="lead generative ai engineer",
            description="Drive ai adoption in company. Keep up with industry practices to modernise the workflow of the company.",
            url="https://greenhouse/bbl-company?posting=6969",
            location="Germany"),
    Posting(source="Greenhouse",
            external_id="no-location-1",
            company="qrs-company",
            title="office manager",
            description="",
            url="https://greenhouse/qrs-company?posting=1",
            location=None),  # no location: let the AI decide, even for a title we'd normally drop
]

EXPECTED = [True, False, True, True, False, True]


def test_passes_filter():
    result = [passes_filter(posting) for posting in POSTINGS]
    assert result == EXPECTED
