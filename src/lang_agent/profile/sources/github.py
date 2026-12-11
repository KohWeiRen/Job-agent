import re

import requests
from ...infrastructure.config import DEFAULT_EVIDENCE_DIR
from ...infrastructure.environment import get_env_variable
from ..evidenceSchema import ProjectEvidenceItem

saved_github_profile_path = DEFAULT_EVIDENCE_DIR / f"github_{get_env_variable("USER_PROFILE", "unknown")}.json"

# How much of each README goes into the evidence. Every assessment and resume prompt carries
# all the evidence, so this keeps prompts small while still giving the model real detail.
README_LENGTH = 2500

def request_github_repositories(user: str) -> list[dict]:
    """Fetch public repositories for a given GitHub user.

    A failed request raises (``requests.RequestException``) instead of returning
    a partial or empty list, so a network problem never overwrites saved evidence.
    """
    
    repos = []
    page = 1
    while True:
        
        params = {
            "per_page": 100,  # Adjust as needed
            "page": page,
            "type": "owner",  # Fetch only repositories owned by the user
        }
        
        url = f"https://api.github.com/users/{user}/repos"
        response = requests.get(url, params=params, timeout=(5, 10))  # (connect timeout, read timeout)
        response.raise_for_status()  # Raise an error for bad responses
        page_data = response.json()
        if not page_data:
            break
        repos.extend(page_data)
        
        page += 1
        
    return repos


def repo_years(repo: dict) -> str | None:
    """The years the repository was active, from its creation and last push.

    GitHub gives timestamps like "2025-03-14T08:00:00Z"; the first 4 characters are the year.
    Returns "2025", "2025 – 2026", or None when GitHub gives no dates.
    """
    years = sorted({stamp[:4] for stamp in (repo.get("created_at"), repo.get("pushed_at")) if stamp})
    if not years:
        return None
    # A repo uploaded after the work was done can be "created" after its last push,
    # so sort: the earlier year always comes first.
    return years[0] if len(years) == 1 else f"{years[0]} – {years[-1]}"


def clean_readme(text: str) -> str | None:
    """The README's prose, without the parts that tell a reader nothing about the work.

    Removes code blocks, images and badges, HTML tags and comments, and link targets
    (keeping the link text), then cuts it to README_LENGTH at a line break.
    Returns None when nothing useful is left.
    """
    text = re.sub(r"```.*?```", "", text, flags=re.DOTALL)    # fenced code blocks
    text = re.sub(r"<!--.*?-->", "", text, flags=re.DOTALL)   # HTML comments
    text = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", text)            # images and badges: ![alt](url)
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)          # links: [text](url) -> text
    text = re.sub(r"<[^>]+>", "", text)                       # any other HTML tag
    lines = [line.rstrip() for line in text.splitlines()]
    text = re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()   # at most one blank line in a row
    if not text:
        return None
    if len(text) > README_LENGTH:
        text = text[:README_LENGTH].rsplit("\n", 1)[0].rstrip() + "\n…"
    return text


def request_readme(repo: dict) -> str | None:
    """The repository's README as cleaned text, or None if it has none.

    Any other failure (network, rate limit) raises, like the repository list does,
    so the sync stops and the saved evidence is kept rather than losing READMEs.
    """
    api_url = repo.get("url")  # e.g. https://api.github.com/repos/<owner>/<name>
    if not api_url:
        return None
    response = requests.get(f"{api_url}/readme", timeout=(5, 10),
                            headers={"Accept": "application/vnd.github.raw+json"})  # the file itself, not JSON
    if response.status_code == 404:
        return None
    response.raise_for_status()
    return clean_readme(response.text)


def repo_to_evidence(repo: dict, readme: str | None = None) -> ProjectEvidenceItem:
    """Convert a GitHub repository dictionary (and its README) to a ProjectEvidenceItem."""
    return ProjectEvidenceItem(
        id=str(repo.get("id")),
        name=repo.get("name"),
        description=repo.get("description") or "No description provided.",
        project_url=repo.get("html_url"),
        dates=repo_years(repo),
        readme=readme,
    )


def create_github_objects(user: str) -> list[ProjectEvidenceItem]:
    """Fetch and convert GitHub repositories, with their READMEs, to ProjectEvidenceItem instances.

    One request for the list plus one per repository: about 10 for 9 repositories, well
    inside GitHub's limit of 60 an hour without a token.
    """
    repos = request_github_repositories(user)
    return [repo_to_evidence(repo, request_readme(repo)) for repo in repos]
        
