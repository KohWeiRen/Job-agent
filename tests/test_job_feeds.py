"""Greenhouse fetcher tests. requests.get is replaced, so nothing leaves the machine."""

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
    monkeypatch.setattr(job_feeds.requests, "get", lambda url, timeout: FakeResponse(BOARD))

    assert job_feeds.fetch_greenhouse("acme") == [EXPECTED]


def test_fetch_greenhouse_raises_on_error(monkeypatch):
    monkeypatch.setattr(job_feeds.requests, "get", lambda url, timeout: FakeResponse(None, status=503))

    with pytest.raises(requests.HTTPError):
        job_feeds.fetch_greenhouse("acme")
