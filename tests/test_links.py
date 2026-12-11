"""Job links sent to the bot: which sites are read through their job feed, and which are not."""

import pytest

from lang_agent.jobs import links

from test_job_feeds import JOB, LEVER_JOB, MCF_JOB


@pytest.fixture
def feed(monkeypatch):
    """Replaces the network: records the API address asked for and returns canned JSON."""
    asked = []

    def fake_get_json(url, params=None, timeout=None):
        asked.append(url)
        if "greenhouse" in url:
            return JOB
        if "lever" in url:
            return LEVER_JOB
        if "ashbyhq" in url:
            return {"jobs": [{"id": "8f564ed0-aaaa-bbbb-cccc-1234567890ab", "title": "Backend Engineer",
                              "jobUrl": "https://jobs.ashbyhq.com/thoughtworks/8f564ed0-aaaa-bbbb-cccc-1234567890ab",
                              "location": "Singapore", "descriptionPlain": "Go."}]}
        return MCF_JOB
    monkeypatch.setattr(links, "get_json", fake_get_json)
    return asked


@pytest.mark.parametrize("link, api, source", [
    ("https://boards.greenhouse.io/acme/jobs/101", "boards-api.greenhouse.io/v1/boards/acme/jobs/101", "greenhouse"),
    ("https://job-boards.greenhouse.io/acme/jobs/101?utm=x", "boards-api.greenhouse.io/v1/boards/acme/jobs/101", "greenhouse"),
    ("https://acme.com/careers/search?gh_jid=101", "boards-api.greenhouse.io/v1/boards/acme/jobs/101", "greenhouse"),
    ("https://jobs.lever.co/nium/0b6c7a9e-1111-2222-3333-444455556666/apply",
     "api.lever.co/v0/postings/nium/0b6c7a9e-1111-2222-3333-444455556666", "lever"),
    ("https://jobs.ashbyhq.com/thoughtworks/8f564ed0-aaaa-bbbb-cccc-1234567890ab",
     "api.ashbyhq.com/posting-api/job-board/thoughtworks", "ashby"),
    ("https://www.mycareersfuture.gov.sg/job/it/software-engineer-acme-0123456789abcdef0123456789abcdef",
     "api.mycareersfuture.gov.sg/v2/jobs/0123456789abcdef0123456789abcdef", "mycareersfuture"),
])
def test_links_to_sites_with_a_job_feed_are_read_from_the_feed(feed, link, api, source):
    posting = links.posting_from_link(link)

    assert posting.source == source
    assert api in feed[0]


def test_lever_and_ashby_jobs_get_the_company_name_from_the_board_list(feed):
    assert links.posting_from_link("https://jobs.lever.co/nium/0b6c7a9e-1111-2222-3333-444455556666").company == "Nium"
    assert links.posting_from_link(
        "https://jobs.ashbyhq.com/thoughtworks/8f564ed0-aaaa-bbbb-cccc-1234567890ab").company == "Thoughtworks"


@pytest.mark.parametrize("link", [
    "https://sg.jobstreet.com/job/12345678",
    "https://sg.indeed.com/viewjob?jk=abc123",
    "https://www.linkedin.com/jobs/view/123",
    "https://boards.greenhouse.io/acme",                   # a whole board, not one job
])
def test_other_links_are_not_opened(feed, link):
    assert links.posting_from_link(link) is None
    assert feed == []                                      # nothing was fetched


def test_only_a_message_that_is_just_a_link_counts_as_a_link():
    assert links.link_in("  https://jobs.lever.co/acme/x \n") == "https://jobs.lever.co/acme/x"
    assert links.link_in("Look at https://jobs.lever.co/acme/x please") is None
    assert links.site_name("https://www.indeed.com/viewjob?jk=1") == "indeed.com"
