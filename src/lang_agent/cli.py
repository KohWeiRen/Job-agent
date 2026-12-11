"""The one entry point: `uv run job-agent <command>`.

    job-agent bot           Run the Telegram bot (stays running). Handles pasted jobs and button taps.
    job-agent monitor       One monitor run: sync profile, fetch new postings, assess, alert, draft resumes.
    job-agent monitor --every-hours 4   The same, repeated every 4 hours (the Docker monitor container).
    job-agent sync-profile  Refresh evidence/ from GitHub (and LinkedIn if its export changed).
    job-agent init-db       Create the database tables. Optional: bot and monitor do this themselves.

In deployment the bot runs all the time and the monitor runs on a schedule (e.g. every few hours).
Imports are inside each branch so a command only loads what it needs (the bot doesn't load the monitor).
"""

import argparse


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="job-agent", description="Self-hosted job-search assistant.")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("bot", help="Run the Telegram bot (stays running).")
    monitor = commands.add_parser("monitor", help="One monitor run: fetch, assess, alert, draft resumes.")
    monitor.add_argument("--every-hours", type=float, metavar="N",
                         help="Keep running: start a new run N hours after each one finishes.")
    commands.add_parser("sync-profile", help="Refresh evidence from GitHub and LinkedIn.")
    commands.add_parser("init-db", help="Create the database tables (bot and monitor also do this).")
    args = parser.parse_args(argv)

    if args.command == "bot":
        from .delivery.bot import main as run_bot
        run_bot()
    elif args.command == "monitor":
        from .jobs.monitor import run_monitor, run_monitor_every
        if args.every_hours:
            run_monitor_every(args.every_hours)
        else:
            run_monitor()
    elif args.command == "sync-profile":
        from .profile.sync import sync_profile
        sync_profile()
    elif args.command == "init-db":
        from .infrastructure.db import setup_database
        setup_database()
        print("database ready")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
