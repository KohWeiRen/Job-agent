"""The job-agent command picks the right function for each subcommand. Nothing real runs."""

import pytest

from lang_agent import cli
from lang_agent.delivery import bot
from lang_agent.infrastructure import db
from lang_agent.jobs import monitor
from lang_agent.profile import sync


@pytest.mark.parametrize("command, module, name", [
    ("bot", bot, "main"),
    ("monitor", monitor, "run_monitor"),
    ("sync-profile", sync, "sync_profile"),
    ("init-db", db, "setup_database"),
])
def test_each_command_runs_its_function(monkeypatch, command, module, name):
    called = []
    monkeypatch.setattr(module, name, lambda *args: called.append(command))

    assert cli.main([command]) == 0
    assert called == [command]


def test_unknown_command_is_refused():
    with pytest.raises(SystemExit):
        cli.main(["deploy"])


def test_monitor_keeps_going_when_the_profile_sync_fails(monkeypatch, capsys):
    def broken_sync(model):
        raise ConnectionError("GitHub is down")
    monkeypatch.setattr(monitor, "sync_profile", broken_sync)

    monitor.sync_profile_safely(model=None)  # must not raise

    assert "using the evidence already saved" in capsys.readouterr().out


def test_sync_command_points_the_bot_at_the_new_evidence(monkeypatch):
    new_evidence = ["new item 1", "new item 2"]
    monkeypatch.setattr(bot, "sync_profile", lambda model: None)
    monkeypatch.setattr(bot, "load_profile", lambda folder: new_evidence)
    review_context = type("FakeReviewContext", (), {"evidence": ["old"]})()
    bot_data = {"model": object(), "evidence": ["old"], "review_context": review_context}

    assert bot.sync_and_reload(bot_data) == 2
    assert bot_data["evidence"] is new_evidence and review_context.evidence is new_evidence


def test_monitor_every_hours_repeats_and_survives_a_failed_run(monkeypatch, capsys):
    runs, sleeps = [], []

    def flaky_run():
        runs.append(len(runs) + 1)
        if len(runs) == 1:
            raise ConnectionError("model is down")   # the first run fails...

    def fake_sleep(seconds):
        sleeps.append(seconds)
        if len(sleeps) == 2:
            raise KeyboardInterrupt                  # stop the endless loop after 2 runs

    monkeypatch.setattr(monitor, "run_monitor", flaky_run)
    monkeypatch.setattr(monitor.time, "sleep", fake_sleep)

    with pytest.raises(KeyboardInterrupt):
        cli.main(["monitor", "--every-hours", "4"])

    assert runs == [1, 2]                            # ...and the second still happens
    assert sleeps == [15 * 60, 4 * 3600]             # the failed run is retried after 15 minutes
    out = capsys.readouterr().out
    assert "Monitor run failed" in out
    assert "Next monitor run in 15 minutes" in out and "Next monitor run in 4 hours" in out


def test_database_setup_runs_under_a_lock(monkeypatch):
    """Bot and monitor start together; the lock makes the second wait instead of clashing."""
    events = []

    class FakeConnection:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            events.append("close (lock released)")

        def execute(self, sql, params=None):
            events.append("lock" if "pg_advisory_lock" in sql else "app tables")

    class FakeCheckpointer:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            pass

        def setup(self):
            events.append("langgraph tables")

    monkeypatch.setattr(db, "open_connection", FakeConnection)
    monkeypatch.setattr(db, "open_postgres_checkpointer", FakeCheckpointer)

    db.setup_database()

    assert events == ["lock", "langgraph tables", "app tables", "close (lock released)"]
