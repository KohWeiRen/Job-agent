"""Turn a job link sent to the bot into a Posting, for the job sites with an official job feed.

Supported: Greenhouse, Lever, Ashby and MyCareersFuture links. The job is read from the site's
public API, the same feed the monitor uses, never by loading the web page.

Other sites (JobStreet, Indeed, LinkedIn, ...) return None. Their terms forbid automated
reading, so for those you copy the posting's text into the chat instead.
"""

import re
from urllib.parse import parse_qs, urlparse

import requests

from .boards import ASHBY_BOARDS, LEVER_BOARDS
from .job_feeds import ashby_posting, get_json, greenhouse_posting, lever_posting, mcf_posting
from .postings import Posting

LINK_ONLY = re.compile(r"^\s*(https?://\S+)\s*$")
GREENHOUSE_PATH = re.compile(r"^/(?:embed/)?([\w-]+)/jobs/(\d+)")       # /<board>/jobs/<id>
LEVER_OR_ASHBY_PATH = re.compile(r"^/([\w.-]+)/([0-9a-f-]{36})")      # /<board>/<uuid>
MCF_JOB_ID = re.compile(r"([0-9a-f]{32})/?$")                          # ...-<32 hex digits>

PASTE_INSTEAD = ("I can't open links from {site}: its terms don't allow programs to read it. "
                 "Open the job, select all of its text, copy it and paste it here instead.")


def link_in(text: str) -> str | None:
    """The link, if the message is nothing but one link."""
    match = LINK_ONLY.match(text)
    return match.group(1) if match else None


def site_name(url: str) -> str:
    host = urlparse(url).hostname or url
    return host.removeprefix("www.")


def posting_from_link(url: str) -> Posting | None:
    """Read one job from its site's API. None if the site isn't supported.

    Raises requests.RequestException if the site is supported but the job can't be read
    (for example, it was taken down).
    """
    parsed = urlparse(url)
    host, path = (parsed.hostname or "").lower(), parsed.path

    if host.endswith("greenhouse.io") and (match := GREENHOUSE_PATH.match(path)):
        return greenhouse_job(*match.groups())
    if "gh_jid" in parsed.query:
        # A company careers page that embeds Greenhouse, e.g. stripe.com/jobs/search?gh_jid=123.
        # The board name is usually in a for= parameter, otherwise the company's domain name.
        query = parse_qs(parsed.query)
        board = query.get("for", [host.split(".")[-2] if host.count(".") else host])[0]
        return greenhouse_job(board, query["gh_jid"][0])
    if host == "jobs.lever.co" and (match := LEVER_OR_ASHBY_PATH.match(path)):
        board, job_id = match.groups()
        job = get_json(f"https://api.lever.co/v0/postings/{board}/{job_id}?mode=json")
        return lever_posting(job, LEVER_BOARDS.get(board, board.replace("-", " ").title()))
    if host == "jobs.ashbyhq.com" and (match := LEVER_OR_ASHBY_PATH.match(path)):
        board, job_id = match.groups()
        jobs = get_json(f"https://api.ashbyhq.com/posting-api/job-board/{board}")["jobs"]
        job = next((job for job in jobs if job["id"] == job_id), None)
        if job is None:
            raise requests.HTTPError(f"job {job_id} is no longer on the {board} board")
        return ashby_posting(job, ASHBY_BOARDS.get(board, board.replace("-", " ").title()))
    if host.endswith("mycareersfuture.gov.sg") and (match := MCF_JOB_ID.search(path)):
        return mcf_posting(get_json(f"https://api.mycareersfuture.gov.sg/v2/jobs/{match.group(1)}"))
    return None


def greenhouse_job(board: str, job_id: str) -> Posting:
    return greenhouse_posting(get_json(f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs/{job_id}?content=true"))
