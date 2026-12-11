from contextlib import AbstractContextManager
from pathlib import Path

import psycopg
from langgraph.checkpoint.postgres import PostgresSaver

from .environment import get_env_variable

# The app's own tables (postings). Every statement is "CREATE ... IF NOT EXISTS",
# so running it again on a database that already has them changes nothing.
SCHEMA_PATH = Path(__file__).with_name("schema.sql")

# Any fixed number works: it only has to be the same in every process that runs the setup.
SETUP_LOCK_ID = 4_105_201


def _database_url() -> str:
    database_url = get_env_variable("DATABASE_URL")
    if not database_url:
        raise ValueError("Set DATABASE_URL in .env or the environment.")
    return database_url


def open_postgres_checkpointer() -> AbstractContextManager[PostgresSaver]:
    """Return a context manager for a PostgreSQL checkpointer (LangGraph's saved runs)."""
    return PostgresSaver.from_conn_string(_database_url())


# Seconds to wait for Postgres to accept a connection. Generous, because a small server that is
# busy assessing hundreds of postings can be slow to answer; a connection error is raised after it.
CONNECT_TIMEOUT = 30


def open_connection() -> psycopg.Connection:
    """Open a connection for the app's own tables. Use it in a with block: it commits on exit."""
    return psycopg.connect(_database_url(), connect_timeout=CONNECT_TIMEOUT)


def setup_database() -> None:
    """Create every table the app needs, if it is missing. Safe to run on every start.

    The bot and the monitor both call this first, so a fresh database (a new server, a reset
    container) works without any manual init step.

    They start at the same moment, so the setup is wrapped in a database lock. LangGraph's
    setup() reads which migrations are done and then records the ones it runs; two processes
    doing that at once on an empty database both record the same migration and the second
    fails ("duplicate key ... checkpoint_migrations_pkey"). With the lock, the second process
    waits, then finds everything done and changes nothing. Like a std::mutex, but across
    processes, held by the database.
    """
    with open_connection() as connection:
        # Session-level advisory lock: blocks until no other process holds SETUP_LOCK_ID, and is
        # released automatically when this connection closes at the end of the with block.
        connection.execute("SELECT pg_advisory_lock(%s::bigint)", (SETUP_LOCK_ID,))
        with open_postgres_checkpointer() as checkpointer:
            checkpointer.setup()  # LangGraph's checkpoint tables; it skips steps already done
        connection.execute(SCHEMA_PATH.read_text(encoding="utf-8"))
