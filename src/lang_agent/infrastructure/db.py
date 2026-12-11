from contextlib import AbstractContextManager
from pathlib import Path

import psycopg
from langgraph.checkpoint.postgres import PostgresSaver

from .environment import get_env_variable

# The app's own tables (postings). Every statement is "CREATE ... IF NOT EXISTS",
# so running it again on a database that already has them changes nothing.
SCHEMA_PATH = Path(__file__).with_name("schema.sql")


def _database_url() -> str:
    database_url = get_env_variable("DATABASE_URL")
    if not database_url:
        raise ValueError("Set DATABASE_URL in .env or the environment.")
    return database_url


def open_postgres_checkpointer() -> AbstractContextManager[PostgresSaver]:
    """Return a context manager for a PostgreSQL checkpointer (LangGraph's saved runs)."""
    return PostgresSaver.from_conn_string(_database_url())


def open_connection() -> psycopg.Connection:
    """Open a connection for the app's own tables. Use it in a with block: it commits on exit."""
    return psycopg.connect(_database_url(), connect_timeout=5)


def setup_database() -> None:
    """Create every table the app needs, if it is missing. Safe to run on every start.

    The bot and the monitor both call this first, so a fresh database (a new server, a reset
    container) works without any manual init step.
    """
    with open_postgres_checkpointer() as checkpointer:
        checkpointer.setup()  # LangGraph's checkpoint tables; it skips steps already done
    with open_connection() as connection:
        connection.execute(SCHEMA_PATH.read_text(encoding="utf-8"))
