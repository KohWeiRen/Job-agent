"""GitHub importer tests. requests.get is replaced, so nothing leaves the machine."""

import pytest
import requests

from lang_agent.profile.sources import github


class FakeResponse:
    def __init__(self, data, status=200):
        self.data = data
        self.status = status

    def raise_for_status(self):
        if self.status >= 400:
            raise requests.HTTPError(f"{self.status} error")

    def json(self):
        return self.data


REPO = {"id": 42, "name": "demo", "description": None, "html_url": "https://github.com/someone/demo"}


def test_create_github_objects_reads_every_page(monkeypatch):
    pages = {1: [REPO], 2: [REPO | {"id": 43, "name": "second"}], 3: []}
    monkeypatch.setattr(github.requests, "get", lambda url, params, timeout: FakeResponse(pages[params["page"]]))

    projects = github.create_github_objects("someone")

    assert [p.id for p in projects] == ["42", "43"]
    assert projects[0].kind == "project"
    assert projects[0].description == "No description provided."


def test_failed_request_raises_instead_of_returning_nothing(monkeypatch):
    responses = iter([FakeResponse([REPO]), FakeResponse(None, status=503)])
    monkeypatch.setattr(github.requests, "get", lambda url, params, timeout: next(responses))

    with pytest.raises(requests.HTTPError):
        github.create_github_objects("someone")


def test_project_dates_come_from_the_repository_activity():
    assert github.repo_years({"created_at": "2026-01-05T00:00:00Z", "pushed_at": "2026-11-30T00:00:00Z"}) == "2026"
    assert github.repo_years({"created_at": "2025-03-14T00:00:00Z", "pushed_at": "2026-02-01T00:00:00Z"}) == "2025 – 2026"
    assert github.repo_years({}) is None
    assert github.repo_to_evidence(REPO | {"created_at": "2025-03-14T00:00:00Z"}).dates == "2025"


def test_project_dates_are_in_order_when_the_repo_was_created_after_its_last_push():
    assert github.repo_years({"created_at": "2026-02-01T00:00:00Z", "pushed_at": "2025-06-01T00:00:00Z"}) == "2025 – 2026"


def test_readme_is_cleaned_down_to_its_prose():
    raw = """# Demo
![build](https://img.shields.io/badge/build-passing-green)
<!-- a hidden note -->
<p align="center">A <b>search</b> tool.</p>

Built with [FastAPI](https://fastapi.tiangolo.com) and Postgres.



```bash
pip install demo
```
Cut query time from 2 s to 200 ms."""

    assert github.clean_readme(raw) == (
        "# Demo\n\nA search tool.\n\nBuilt with FastAPI and Postgres.\n\nCut query time from 2 s to 200 ms.")
    assert github.clean_readme("```\nonly code\n```") is None


def test_long_readme_is_cut_at_a_line_break():
    text = github.clean_readme("\n".join(f"Line {n} of a long README." for n in range(500)))
    assert len(text) <= github.README_LENGTH + 2 and text.endswith("\n…")
    assert text.splitlines()[-2].startswith("Line ")            # no half line before the "…"


class FakeReadmeResponse:
    def __init__(self, text, status_code=200):
        self.text = text
        self.status_code = status_code

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f"{self.status_code} error")


def test_projects_come_with_their_readme(monkeypatch):
    api_repo = REPO | {"url": "https://api.github.com/repos/someone/demo"}
    no_readme = REPO | {"id": 43, "url": "https://api.github.com/repos/someone/bare"}
    calls = []

    def fake_get(url, params=None, headers=None, timeout=None):
        calls.append(url)
        if url.endswith("/users/someone/repos"):
            return FakeResponse([api_repo, no_readme] if params["page"] == 1 else [])
        assert headers["Accept"] == "application/vnd.github.raw+json"   # ask for the raw file
        return FakeReadmeResponse("A demo tool.") if "/demo/" in url else FakeReadmeResponse("", 404)

    monkeypatch.setattr(github.requests, "get", fake_get)
    demo, bare = github.create_github_objects("someone")

    assert demo.readme == "A demo tool."
    assert bare.readme is None                                   # 404 = no README, not an error
    assert "https://api.github.com/repos/someone/demo/readme" in calls


def test_readme_failure_stops_the_sync(monkeypatch):
    api_repo = REPO | {"url": "https://api.github.com/repos/someone/demo"}

    def fake_get(url, params=None, headers=None, timeout=None):
        if url.endswith("/repos"):
            return FakeResponse([api_repo] if params["page"] == 1 else [])
        return FakeReadmeResponse("", 403)                       # e.g. GitHub's rate limit

    monkeypatch.setattr(github.requests, "get", fake_get)
    with pytest.raises(requests.HTTPError):
        github.create_github_objects("someone")
