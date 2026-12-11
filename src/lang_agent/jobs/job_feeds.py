import html
import requests
from pathlib import Path
from .postings import Posting
from bs4 import BeautifulSoup

def clean_html(text: str) -> str:
    return BeautifulSoup(html.unescape(text), "html.parser").get_text(" ", strip=True)

def fetch_greenhouse(board: str, timeout: int = 10) -> list[Posting]:
    url = f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs?content=true"
    response = requests.get(url, timeout=timeout)
    response.raise_for_status()
    return parse_greenhouse(response.json())
        

def save_greenhouse_postings(data: dict, path: Path) -> None:
    pass

def parse_greenhouse(data: dict) -> list[Posting]:
    return  [
        Posting(
            source="greenhouse",
            external_id=str(job["id"]),
            company=job["company_name"],
            title=job["title"],
            url=job["absolute_url"],
            location=(job.get("location") or {}).get("name"),
            updated_at=job.get("updated_at"),
            description=clean_html(job.get("content", ""))
        )
        for job in data["jobs"]]
    