import os
from pathlib import Path
from typing import TypeVar

from dotenv import load_dotenv

T = TypeVar("T")


def get_env_variable(
    env_name: str, default_val: T | None = None, path: Path | None = None
) -> str | T | None:
    """Read a setting from the environment or the local .env file."""
    dotenv_path = path if path is not None else Path.cwd() / ".env"
    load_dotenv(dotenv_path=dotenv_path)

    raw_value = os.getenv(env_name)
    if raw_value is None:
        return default_val
    if default_val is None:
        return raw_value
    if isinstance(default_val, bool):
        return raw_value.strip().lower() in ("true", "1", "yes", "on")

    try:
        return type(default_val)(raw_value)
    except (ValueError, TypeError):
        return default_val
