"""Read job postings from public job feeds: Greenhouse, Lever, Ashby and MyCareersFuture.

Each source has a fetch_* function (the network call) and a parse_* function (JSON -> Posting).
They are kept apart so the parsing can be tested without the network. A fetch raises
requests.RequestException on any failure; the monitor catches it and skips that board.
"""

import html
from datetime import datetime, timezone

import requests
from bs4 import BeautifulSoup

from .postings import Posting

HEADERS = {"User-Agent": "job-agent (personal job search)"}
TIMEOUT = 30  # seconds; some boards return several MB of JSON

MCF_JOBS_URL = "https://api.mycareersfuture.gov.sg/v2/jobs"
MCF_PAGE_SIZE = 100


def clean_html(text: str) -> str:
    return BeautifulSoup(html.unescape(text), "html.parser").get_text(" ", strip=True)


def get_json(url: str, params: dict | None = None, timeout: int = TIMEOUT):
    """GET a JSON feed. Raises requests.RequestException (HTTPError for 4xx/5xx) on failure."""
    response = requests.get(url, params=params, headers=HEADERS, timeout=timeout)
    response.raise_for_status()
    return response.json()


# ---- Greenhouse: boards-api.greenhouse.io ----

def fetch_greenhouse(board: str, timeout: int = TIMEOUT) -> list[Posting]:
    return parse_greenhouse(get_json(f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs?content=true",
                                     timeout=timeout))


def parse_greenhouse(data: dict) -> list[Posting]:
    return [greenhouse_posting(job) for job in data["jobs"]]


def greenhouse_posting(job: dict) -> Posting:
    return Posting(
        source="greenhouse",
        external_id=str(job["id"]),
        company=job["company_name"],
        title=job["title"],
        url=job["absolute_url"],
        location=(job.get("location") or {}).get("name"),
        updated_at=job.get("updated_at"),
        description=clean_html(job.get("content", "")),
    )


# ---- Lever: api.lever.co ----

def fetch_lever(board: str, company: str, timeout: int = TIMEOUT) -> list[Posting]:
    return parse_lever(get_json(f"https://api.lever.co/v0/postings/{board}?mode=json", timeout=timeout), company)


def parse_lever(jobs: list[dict], company: str) -> list[Posting]:
    return [lever_posting(job, company) for job in jobs]


def lever_posting(job: dict, company: str) -> Posting:
    """Lever splits a posting into an opening, titled lists (requirements, ...) and a closing part."""
    categories = job.get("categories") or {}
    places = categories.get("allLocations") or [categories.get("location")]
    parts = [job.get("descriptionPlain") or ""]
    parts += [f"{item.get('text', '')}: {clean_html(item.get('content', ''))}" for item in job.get("lists") or []]
    parts.append(job.get("additionalPlain") or "")
    created = job.get("createdAt")  # milliseconds since 1970
    return Posting(
        source="lever",
        external_id=job["id"],
        company=company,
        title=job["text"],
        url=job["hostedUrl"],
        location=", ".join(place for place in places if place) or None,
        updated_at=datetime.fromtimestamp(created / 1000, tz=timezone.utc) if created else None,
        description="\n\n".join(part.strip() for part in parts if part.strip()),
    )


# ---- Ashby: api.ashbyhq.com ----

def fetch_ashby(board: str, company: str, timeout: int = TIMEOUT) -> list[Posting]:
    return parse_ashby(get_json(f"https://api.ashbyhq.com/posting-api/job-board/{board}", timeout=timeout), company)


def parse_ashby(data: dict, company: str) -> list[Posting]:
    return [ashby_posting(job, company) for job in data["jobs"] if job.get("isListed", True)]


def ashby_posting(job: dict, company: str) -> Posting:
    places = [job.get("location")] + [extra.get("location") for extra in job.get("secondaryLocations") or []]
    return Posting(
        source="ashby",
        external_id=job["id"],
        company=company,
        title=job["title"],
        url=job["jobUrl"],
        location=" | ".join(place for place in places if place) or None,
        updated_at=job.get("publishedAt"),
        description=job.get("descriptionPlain") or "",
    )


# ---- MyCareersFuture: api.mycareersfuture.gov.sg ----

def fetch_mycareersfuture(search: str, pages: int, timeout: int = TIMEOUT) -> list[Posting]:
    """The newest `pages` pages of one search, newest first."""
    postings = []
    for page in range(pages):
        data = get_json(MCF_JOBS_URL, timeout=timeout, params={
            "search": search, "limit": MCF_PAGE_SIZE, "page": page, "sortBy": "new_posting_date"})
        postings += parse_mycareersfuture(data)
        if not (data.get("_links") or {}).get("next"):
            break  # that was the last page
    return postings


def parse_mycareersfuture(data: dict) -> list[Posting]:
    return [mcf_posting(job) for job in data["results"]]


def mcf_posting(job: dict) -> Posting:
    """MCF gives structured facts (experience, level, salary) besides the text; they go in front
    of the description so the assessment sees them."""
    # An agency posting for a client names the client as the hiring company, unless it is hidden.
    company = ((job.get("hiringCompany") or {}).get("name")
               or (job.get("postedCompany") or {}).get("name") or "Unknown company")
    facts = []
    if job.get("minimumYearsExperience") is not None:
        facts.append(f"Minimum experience: {job['minimumYearsExperience']} years")
    levels = ", ".join(level["position"] for level in job.get("positionLevels") or [])
    if levels:
        facts.append(f"Level: {levels}")
    salary = job.get("salary") or {}
    if salary.get("minimum") and salary.get("maximum"):
        period = ((salary.get("type") or {}).get("salaryType") or "").lower()
        facts.append(f"Salary: SGD {salary['minimum']:,} to {salary['maximum']:,} {period}".rstrip())
    metadata = job.get("metadata") or {}
    overseas = (job.get("address") or {}).get("isOverseas")
    return Posting(
        source="mycareersfuture",
        external_id=job["uuid"],
        company=company,
        title=job["title"],
        url=metadata.get("jobDetailsUrl") or f"https://www.mycareersfuture.gov.sg/job/{job['uuid']}",
        location=None if overseas else "Singapore",  # None: overseas; the assessment decides
        updated_at=metadata.get("updatedAt"),
        description="\n".join(facts + [clean_html(job.get("description") or "")]),
    )
