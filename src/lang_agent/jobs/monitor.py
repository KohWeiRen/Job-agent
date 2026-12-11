import time
from concurrent.futures import ThreadPoolExecutor

import requests

from ..delivery.telegram import format_text, send_text
from ..infrastructure.chat_models import create_chat_model
from ..infrastructure.config import DEFAULT_EVIDENCE_DIR
from ..infrastructure.db import open_connection, setup_database
from ..profile.evidence import load_profile
from ..profile.sync import sync_profile
from .assessment import batch_assess
from .job_feeds import fetch_greenhouse
from .postings import Posting
from .preferences import passes_filter
from .review_runner import DRAFT_MODEL_TIMEOUT, MAX_DRAFTS_PER_RUN, make_review_context, should_draft, start_review
from .store import insert_into_postings, update_posting_assessment, update_posting_status

boards = ["Stripe", "Vercel", "GitLab", "GovTech"]

def fetch_postings() -> list[Posting]:
    print("-------------Fetching greenhouse-------------")
    postings = []
    for board in boards:
        try:
            postings.extend(fetch_greenhouse(board=board))
        except requests.RequestException as e:
            print(f"Skipped greenhouse/{board}: {e}")
    return postings
 
 
def try_start_review(context, posting: Posting, assessment) -> bool:
    """Draft and send one resume for review. A failure is printed and skips only this job."""
    try:
        print(f"Drafting resume for {posting.identity} ({posting.title})")
        start_review(context, posting, assessment)
        return True
    except Exception as e:
        print(f"Could not draft a resume for {posting.identity}: {e!r}")
        return False


def sync_profile_safely(model) -> None:
    """Refresh evidence from GitHub (and LinkedIn if its export changed). A failure keeps the old evidence."""
    try:
        sync_profile(model)
    except Exception as e:
        print(f"Profile sync failed, using the evidence already saved: {e!r}")


def run_monitor() -> None:
    """One monitor run: set up the database, refresh your profile, fetch new postings,
    assess them, alert you, and draft resumes for the best ones."""
    setup_database()

    # Resume drafts are long model calls, so this model gets a longer timeout than the default.
    model = create_chat_model(timeout=DRAFT_MODEL_TIMEOUT)
    sync_profile_safely(model)  # so a project you just pushed to GitHub is used in this run
    evidences = load_profile(DEFAULT_EVIDENCE_DIR)
    review_context = make_review_context(model, evidences)  # reads evidence/contact.json now, before any work
    
    postings = fetch_postings()
    with open_connection() as connection:
        shortlisted = []
        assessed = []
        new_postings = [p for p in postings if insert_into_postings(connection, p)]
        for p in new_postings:
            if passes_filter(p):
                shortlisted.append(p)
                update_posting_status(connection=connection, identity=p.identity, status="shortlisted")
            else:
                update_posting_status(connection=connection, identity=p.identity, status="rejected")
        
    for p, a in batch_assess(model=model, postings=shortlisted, evidences=evidences):
        if a is None:
            continue
        assessed.append((p, a))
        with open_connection() as connection:
            update_posting_assessment(connection=connection, identity=p.identity, status="assessed", assessment=a)

    # Worth applying to (should_draft holds even if the model forgets that eligibility "no" means skip),
    # best score first. The top MAX_DRAFTS_PER_RUN get a resume; the rest get a text alert only.
    eligible = sorted([(p, a) for p, a in assessed if should_draft(a)], key=lambda pa: pa[1].score, reverse=True)
    to_draft, alert_only = eligible[:MAX_DRAFTS_PER_RUN], eligible[MAX_DRAFTS_PER_RUN:]

    # Jobs that get a resume don't get a separate alert: their review message already has
    # the same details (score, verdict, link, eligibility, why, gaps) right above the PDF.
    for p, a in alert_only:
        try:
            send_text(format_text(p, a))
        except Exception as e:
            print(f"Could not send alert for {p.identity}: {e}")

    # Each one is drafted, sent to Telegram (details + PDF with Approve / Request changes / Decline),
    # and then paused in Postgres until you tap a button (the bot handles the tap).
    with ThreadPoolExecutor(max_workers=3) as pool:
        started = list(pool.map(lambda pa: try_start_review(review_context, *pa), to_draft))

    for p, a in assessed:
        print(f"{p.company:10} | {p.title[:50]:50} | {p.location} | {a.score} | {a.verdict}")
    print(f"{len(shortlisted)} shortlisted, {len(new_postings)} new of {len(postings)} postings")
    print(f"{sum(started)} of {len(to_draft)} resumes drafted and sent for review")



def run_monitor_every(hours: float) -> None:
    """Run the monitor, wait `hours`, run it again, forever. For the Docker monitor container.

    A failed run (no network, model down) is printed and the loop carries on, so one bad
    run never stops the schedule. Ctrl-C or `docker compose stop` ends it.
    """
    while True:
        try:
            run_monitor()
        except Exception as e:
            print(f"Monitor run failed: {e!r}")
        print(f"Next monitor run in {hours:g} hours")
        time.sleep(hours * 3600)


if __name__ == "__main__":
    run_monitor()
