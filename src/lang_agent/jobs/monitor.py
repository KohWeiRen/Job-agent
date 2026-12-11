import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from functools import partial
from typing import Callable

import psycopg

from ..delivery.telegram import send_text
from ..infrastructure.chat_models import create_chat_model
from ..infrastructure.config import DEFAULT_EVIDENCE_DIR
from ..infrastructure.db import open_connection, setup_database
from ..profile.evidence import load_profile
from ..profile.sync import sync_profile
from .assessment import batch_assess
from .boards import ASHBY_BOARDS, GREENHOUSE_BOARDS, LEVER_BOARDS, MCF_PAGES, MCF_SEARCHES
from .job_feeds import fetch_ashby, fetch_greenhouse, fetch_lever, fetch_mycareersfuture
from .postings import Posting
from .preferences import passes_filter
from .review_runner import (DRAFT_MODEL_TIMEOUT, DRAFT_WORKERS, ReviewBusy, finish_review, make_review_context,
                            needs_finishing, next_step, should_draft)
from .store import insert_into_postings, postings_with_status, update_posting_assessment, update_posting_status

FETCH_WORKERS = 8  # boards read at once; each is one request (MyCareersFuture: one per page)


def job_sources() -> list[tuple[str, Callable[[], list[Posting]]]]:
    """Every feed to read, as (name for the log, function that reads it). The lists are in boards.py."""
    return ([(f"greenhouse/{board}", partial(fetch_greenhouse, board)) for board in GREENHOUSE_BOARDS]
            + [(f"lever/{board}", partial(fetch_lever, board, name)) for board, name in LEVER_BOARDS.items()]
            + [(f"ashby/{board}", partial(fetch_ashby, board, name)) for board, name in ASHBY_BOARDS.items()]
            + [(f"mycareersfuture/{search}", partial(fetch_mycareersfuture, search, MCF_PAGES))
               for search in MCF_SEARCHES])


def read_source(source: tuple[str, Callable[[], list[Posting]]]) -> list[Posting]:
    """One feed. A failure (site down, board renamed, unexpected data) skips only this feed."""
    name, fetch = source
    try:
        return fetch()
    except Exception as e:
        print(f"Skipped {name}: {e!r}")
        return []


def fetch_postings() -> list[Posting]:
    """Every posting on every feed, each once (two MyCareersFuture searches can find the same job)."""
    sources = job_sources()
    print(f"-------------Fetching {len(sources)} job feeds-------------")
    with ThreadPoolExecutor(max_workers=FETCH_WORKERS) as pool:
        results = list(pool.map(read_source, sources))
    unique = {p.identity: p for postings in results for p in postings}
    return list(unique.values())


def try_finish_review(context, posting: Posting, assessment, status: str) -> bool:
    """Draft and send one resume, or finish one an earlier run left half done.
    A failure is printed and skips only this job. True if a resume was sent."""
    try:
        print(f"Drafting resume for {posting.identity} ({posting.title})")
        return finish_review(context, posting, assessment, status)
    except ReviewBusy as e:
        print(f"Skipped {posting.identity}: {e}")  # another process has it; it will send the resume
        return False
    except Exception as e:
        print(f"Could not draft a resume for {posting.identity}: {e!r}")
        return False


def find_unfinished_work() -> tuple[list[Posting], list[tuple[Posting, object, str]]]:
    """What earlier runs started but never finished, because they were cut off (a redeploy, a crash):

    - postings marked "shortlisted" but never assessed;
    - jobs worth applying to whose resume never reached you, or whose revision was cut off.

    Returns (postings to assess, (posting, assessment, status) reviews to finish).
    """
    with open_connection() as connection:
        rows = postings_with_status(connection, ["shortlisted", "assessed", "awaiting_review"])
    to_assess = [p for p, _a, status in rows if status == "shortlisted"]
    to_finish = [(p, a, status) for p, a, status in rows
                 if status != "shortlisted" and a is not None and should_draft(a)
                 and needs_finishing(status, next_step(p.identity))]
    return to_assess, to_finish


def save_assessment(posting: Posting, assessment) -> bool:
    """Save one assessment. A failure (the database didn't answer in time) skips only this posting:
    it stays "shortlisted", so the next run assesses it again. True if saved."""
    try:
        with open_connection() as connection:
            update_posting_assessment(connection=connection, identity=posting.identity,
                                      status="assessed", assessment=assessment)
        return True
    except psycopg.Error as e:
        print(f"Could not save the assessment of {posting.identity}; the next run retries it: {e!r}")
        return False


def sync_profile_safely(model) -> None:
    """Refresh evidence from GitHub (and LinkedIn if its export changed). A failure keeps the old evidence."""
    try:
        sync_profile(model)
    except Exception as e:
        print(f"Profile sync failed, using the evidence already saved: {e!r}")


PROGRESS_EVERY = 25  # during a long assessment, send "Assessed N of M" at least this many postings apart
PROGRESS_MESSAGES = 10  # and at most about this many per run, however many postings there are


@dataclass
class MonitorSummary:
    """What one monitor run did. The bot's /search turns it into its final reply."""
    fetched: int = 0         # postings on the job boards
    new: int = 0             # not seen in any earlier run
    shortlisted: int = 0     # passed the free filter
    assessed: int = 0        # scored by the model
    worth_applying: int = 0  # verdict apply or maybe, and eligible
    drafted: int = 0         # resumes drafted and sent for review


def notify(text: str) -> None:
    """Print a progress line and send it to Telegram. Never raises: a progress message is not worth a failed run."""
    print(text)
    try:
        send_text(text)
    except Exception as e:
        print(f"Could not send progress message: {e!r}")


def run_monitor(quiet_when_nothing_new: bool = True) -> MonitorSummary:
    """One monitor run: set up the database, refresh your profile, fetch new postings,
    assess them, and draft a resume for every one worth applying to.

    It first picks up anything an earlier run left unfinished (cut off by a redeploy or a
    crash), so no job is lost. Progress goes to Telegram as it happens. A scheduled run with
    nothing to do stays silent; /search passes quiet_when_nothing_new=False so you always get an answer.
    """
    summary = MonitorSummary()
    setup_database()

    # Resume drafts are long model calls, so this model gets a longer timeout than the default.
    model = create_chat_model(timeout=DRAFT_MODEL_TIMEOUT)
    sync_profile_safely(model)  # so a project you just pushed to GitHub is used in this run
    evidences = load_profile(DEFAULT_EVIDENCE_DIR)
    review_context = make_review_context(model, evidences)  # reads evidence/contact.json now, before any work

    # Before this run marks anything, so its own new postings aren't mistaken for leftovers.
    leftover_to_assess, leftover_to_finish = find_unfinished_work()

    postings = fetch_postings()
    with open_connection() as connection:
        shortlisted = []
        new_postings = [p for p in postings if insert_into_postings(connection, p)]
        for p in new_postings:
            if passes_filter(p):
                shortlisted.append(p)
                update_posting_status(connection=connection, identity=p.identity, status="shortlisted")
            else:
                update_posting_status(connection=connection, identity=p.identity, status="rejected")
    summary.fetched, summary.new, summary.shortlisted = len(postings), len(new_postings), len(shortlisted)

    if leftover_to_assess or leftover_to_finish:
        notify(f"Picking up where an earlier run stopped: {len(leftover_to_assess)} postings to assess, "
               f"{len(leftover_to_finish)} resumes to finish.")
    to_assess = shortlisted + leftover_to_assess

    if not to_assess and not leftover_to_finish:
        if not quiet_when_nothing_new:
            notify(f"Search done: {len(new_postings)} new postings, none passed the filter.")
        print(f"0 shortlisted, {len(new_postings)} new of {len(postings)} postings")
        return summary

    assessed = []
    if to_assess:
        notify(f"Searching: {len(new_postings)} new postings, {len(shortlisted)} passed the filter. "
               f"Assessing {len(to_assess)} now; this takes about 10 seconds per posting.")
        every = max(PROGRESS_EVERY, len(to_assess) // PROGRESS_MESSAGES)
        for done, (p, a) in enumerate(batch_assess(model=model, postings=to_assess, evidences=evidences), start=1):
            if a is not None and save_assessment(p, a):
                assessed.append((p, a))
            if done % every == 0 and done < len(to_assess):
                notify(f"Assessed {done} of {len(to_assess)}...")
    summary.assessed = len(assessed)

    # Every job worth applying to gets a resume: verdict apply or maybe, and not ineligible
    # (should_draft holds even if the model forgets that eligibility "no" means skip).
    # Together with the leftovers, best score first.
    to_draft = [(p, a, "assessed") for p, a in assessed if should_draft(a)] + leftover_to_finish
    to_draft.sort(key=lambda item: item[1].score, reverse=True)
    summary.worth_applying = len(to_draft)

    if not to_draft:
        notify(f"Search done: assessed {len(assessed)}, none worth applying to.")
        return summary

    apply_count = sum(a.verdict == "apply" for _, a, _ in to_draft)
    minutes = round(len(to_draft) * 3 / DRAFT_WORKERS)  # about 3 minutes per resume
    notify(f"{apply_count} apply, {len(to_draft) - apply_count} maybe. "
           f"Drafting {len(to_draft)} resumes, {DRAFT_WORKERS} at a time (about {minutes} minutes); "
           "each arrives with its buttons when ready.")

    # DRAFT_WORKERS at a time is the rate limit: enough to make progress, few enough not to
    # flood the model provider or Telegram. Each draft is sent with Approve / Request changes /
    # Decline, then paused in Postgres until you tap a button (the bot handles the tap).
    with ThreadPoolExecutor(max_workers=DRAFT_WORKERS) as pool:
        started = list(pool.map(lambda item: try_finish_review(review_context, *item), to_draft))
    summary.drafted = sum(started)

    failed = [p.title for (p, _, _), ok in zip(to_draft, started) if not ok]
    notify(f"Search done: {summary.drafted} of {len(to_draft)} resumes sent for review."
           + (f" Not sent: {'; '.join(failed)}. Paste those jobs into the chat to try again." if failed else ""))

    for p, a in assessed:
        print(f"{p.company:10} | {p.title[:50]:50} | {p.location} | {a.score} | {a.verdict}")
    return summary


RETRY_AFTER_FAILURE_MINUTES = 15  # a failed run is retried this soon, not a whole schedule later


def run_monitor_every(hours: float) -> None:
    """Run the monitor, wait `hours`, run it again, forever. For the Docker monitor container.

    A failed run (no network, model down) is printed and the loop carries on, so one bad
    run never stops the schedule. It is retried after RETRY_AFTER_FAILURE_MINUTES (or `hours`,
    if that is sooner) instead of waiting the full schedule.
    Ctrl-C or `docker compose stop` ends it.
    """
    while True:
        try:
            run_monitor()
            wait_hours = hours
        except Exception as e:
            print(f"Monitor run failed: {e!r}")
            wait_hours = min(hours, RETRY_AFTER_FAILURE_MINUTES / 60)
        print(f"Next monitor run in {wait_hours * 60:g} minutes" if wait_hours < 1
              else f"Next monitor run in {wait_hours:g} hours")
        time.sleep(wait_hours * 3600)

if __name__ == "__main__":
    run_monitor()
