"""Job feed tests (Greenhouse, Lever, Ashby, MyCareersFuture). requests.get is replaced, so nothing
leaves the machine. All companies and jobs are synthetic."""

import pytest
import requests

from lang_agent.jobs import job_feeds
from lang_agent.jobs.job_feeds import parse_greenhouse
from lang_agent.jobs.postings import Posting


class FakeResponse:
    """Stands in for requests.Response: only the two methods fetch_greenhouse uses."""

    def __init__(self, data, status=200):
        self.data = data
        self.status = status

    def raise_for_status(self):
        if self.status >= 400:
            raise requests.HTTPError(f"{self.status} error")

    def json(self):
        return self.data


# One job in the shape Greenhouse returns (synthetic company).
JOB = {
    "id": 101,
    "title": "Junior AI Engineer",
    "company_name": "Acme",
    "absolute_url": "https://example.com/jobs/101",
    "location": {"name": "Singapore"},
    "updated_at": "2026-11-20T09:15:42-05:00",
    "content": "&lt;p&gt;We are hiring...&lt;/p&gt;",
}
BOARD = {"jobs": [JOB], "meta": {"total": 1}}

# What parse_greenhouse should turn JOB into.
EXPECTED = Posting(
    source="greenhouse",
    external_id="101",
    company="Acme",
    title="Junior AI Engineer",
    url="https://example.com/jobs/101",
    location="Singapore",
    updated_at="2026-11-20T09:15:42-05:00",
    description="We are hiring...",
)


def test_parse_greenhouse():
    assert parse_greenhouse(BOARD) == [EXPECTED]


def test_missing_location_and_content_become_empty():
    bare = {key: value for key, value in JOB.items() if key not in ("location", "updated_at", "content")}

    [posting] = parse_greenhouse({"jobs": [bare]})

    assert posting.location is None
    assert posting.updated_at is None
    assert posting.description == ""


def test_fetch_greenhouse(monkeypatch):
    monkeypatch.setattr(job_feeds.requests, "get", lambda url, **kwargs: FakeResponse(BOARD))

    assert job_feeds.fetch_greenhouse("acme") == [EXPECTED]


def test_fetch_greenhouse_raises_on_error(monkeypatch):
    monkeypatch.setattr(job_feeds.requests, "get", lambda url, **kwargs: FakeResponse(None, status=503))

    with pytest.raises(requests.HTTPError):
        job_feeds.fetch_greenhouse("acme")


# ---- Lever ----

LEVER_JOB = {
    "id": "0b6c7a9e-1111-2222-3333-444455556666",
    "text": "Software Engineer",
    "hostedUrl": "https://jobs.lever.co/acme/0b6c7a9e-1111-2222-3333-444455556666",
    "categories": {"location": "Singapore", "allLocations": ["Singapore", "Remote"]},
    "createdAt": 1765497600000,
    "descriptionPlain": "Build payment systems.",
    "lists": [{"text": "Requirements", "content": "<li>C++</li><li>Python</li>"}],
    "additionalPlain": "Hybrid work.",
}


def test_parse_lever_joins_the_parts_of_the_posting():
    [posting] = job_feeds.parse_lever([LEVER_JOB], "Acme")

    assert posting.identity == "lever:0b6c7a9e-1111-2222-3333-444455556666"
    assert (posting.company, posting.title, posting.location) == ("Acme", "Software Engineer", "Singapore, Remote")
    assert posting.description == "Build payment systems.\n\nRequirements: C++ Python\n\nHybrid work."
    assert posting.updated_at.year == 2025


# ---- Ashby ----

def test_parse_ashby_lists_every_location_and_skips_unlisted_jobs():
    job = {"id": "a1", "title": "Backend Engineer", "jobUrl": "https://jobs.ashbyhq.com/acme/a1",
           "location": "Singapore", "secondaryLocations": [{"location": "Tokyo"}],
           "descriptionPlain": "Go and Postgres.", "publishedAt": "2026-12-01T00:00:00Z", "isListed": True}
    hidden = {**job, "id": "a2", "isListed": False}

    [posting] = job_feeds.parse_ashby({"jobs": [job, hidden]}, "Acme")

    assert posting.identity == "ashby:a1"
    assert posting.location == "Singapore | Tokyo"
    assert posting.description == "Go and Postgres."


# ---- MyCareersFuture ----

MCF_JOB = {
    "uuid": "0123456789abcdef0123456789abcdef",
    "title": "Software Engineer",
    "postedCompany": {"name": "ACME RECRUITMENT PTE. LTD."},
    "hiringCompany": {"name": "ACME ROBOTICS PTE. LTD."},
    "minimumYearsExperience": 2,
    "positionLevels": [{"position": "Junior Executive"}],
    "salary": {"minimum": 5000, "maximum": 7000, "type": {"salaryType": "Monthly"}},
    "address": {"isOverseas": False},
    "metadata": {"jobDetailsUrl": "https://www.mycareersfuture.gov.sg/job/it/software-engineer-0123456789abcdef0123456789abcdef",
                 "updatedAt": "2026-12-10T02:00:00.000Z"},
    "description": "<p>Write C++ for robots.</p>",
}


def test_mcf_posting_names_the_hiring_company_and_puts_the_facts_first():
    posting = job_feeds.mcf_posting(MCF_JOB)

    assert posting.identity == "mycareersfuture:0123456789abcdef0123456789abcdef"
    assert posting.company == "ACME ROBOTICS PTE. LTD."          # the client, not the agency that posted it
    assert posting.location == "Singapore"
    assert posting.description == ("Minimum experience: 2 years\nLevel: Junior Executive\n"
                                   "Salary: SGD 5,000 to 7,000 monthly\nWrite C++ for robots.")


def test_mcf_posting_without_a_hiring_company_or_facts():
    bare = {key: value for key, value in MCF_JOB.items()
            if key not in ("hiringCompany", "minimumYearsExperience", "positionLevels", "salary")}

    posting = job_feeds.mcf_posting(bare)

    assert posting.company == "ACME RECRUITMENT PTE. LTD."
    assert posting.description == "Write C++ for robots."


def test_fetch_mycareersfuture_reads_newest_pages_until_the_last(monkeypatch):
    asked = []

    def fake_get(url, params=None, **kwargs):
        asked.append((params["search"], params["page"], params["sortBy"]))
        last = params["page"] == 1
        return FakeResponse({"results": [{**MCF_JOB, "uuid": f"{params['page']:032x}"}],
                             "_links": {} if last else {"next": {"href": "..."}}})
    monkeypatch.setattr(job_feeds.requests, "get", fake_get)

    postings = job_feeds.fetch_mycareersfuture("software engineer", pages=5)

    assert len(postings) == 2                                     # page 1 had no "next": stop there
    assert asked == [("software engineer", 0, "new_posting_date"), ("software engineer", 1, "new_posting_date")]
