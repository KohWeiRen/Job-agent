from pathlib import Path

from langchain_core.language_models import BaseChatModel

from ..infrastructure.chat_models import create_chat_model
from ..infrastructure.environment import get_env_variable
from .evidence import save_evidence
from .sources.github import create_github_objects, saved_github_profile_path
from .sources.linkedin import create_linkedin_objects, linkedin_profile_path, saved_linkedin_profile_path

USER = get_env_variable("USER_PROFILE")

def sync_profile(model: BaseChatModel | None = None) -> None:
    """Refresh the evidence files from every configured source.

    Each source is fetched completely before its file is written, so a failure
    leaves the previous file in place.
    """
    if not USER:
        raise ValueError("USER_PROFILE is not set, so there is no profile to sync.")

    github_objects = create_github_objects(USER)
    save_evidence(github_objects, saved_github_profile_path)
    print(f"GitHub: saved {len(github_objects)} projects to {saved_github_profile_path.name}")

    if not linkedin_profile_path.exists():
        print(f"LinkedIn: no export at {linkedin_profile_path.name}, skipped")
    elif _is_up_to_date(saved_linkedin_profile_path, linkedin_profile_path):
        print(f"LinkedIn: {saved_linkedin_profile_path.name} is newer than the export, skipped")
    else:
        linkedin_objects = create_linkedin_objects(model or create_chat_model())
        save_evidence(linkedin_objects, saved_linkedin_profile_path)
        print(f"LinkedIn: saved {len(linkedin_objects)} records to {saved_linkedin_profile_path.name}")

def _is_up_to_date(output: Path, source: Path) -> bool:
    """True when ``output`` exists and was written after ``source`` last changed."""
    return output.exists() and output.stat().st_mtime >= source.stat().st_mtime


if __name__ == "__main__":
    sync_profile()
