"""The listening Telegram bot. It answers only the owner's chat (TELEGRAM_CHAT_ID).

What it handles:
- A pasted job posting, or a link to one on a site with a job feed (jobs/links.py): assess it,
  reply with the assessment, and (if it is worth applying to)
  draft a resume and send it with Approve / Request changes / Decline buttons.
- A tap on one of those buttons, on a draft from the bot or from the monitor:
    Approve -> the job is marked approved and you get the apply link.
    Decline -> the job is marked declined; nothing more is sent about it.
    Request changes -> the bot asks what to change; your next message is the feedback,
                       and the next version of the resume is drafted and sent.
- /retry: continue a draft that failed (e.g. the model timed out).
- /cancel: stop waiting for feedback and get the buttons back.
- /sync: refresh your profile from GitHub (and LinkedIn) and use it from the next job on.
- /search: run a job search now (the same as a scheduled monitor run), with progress messages.
"""

import asyncio
from functools import partial
from typing import Optional

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import (Application, ApplicationBuilder, CallbackQueryHandler, CommandHandler, ContextTypes,
                          MessageHandler, filters)

from ..infrastructure.chat_models import create_chat_model
from ..infrastructure.config import DEFAULT_EVIDENCE_DIR
from ..infrastructure.db import open_connection, setup_database
from ..infrastructure.environment import get_env_variable
from ..jobs.assessment import Assessment, assess
from ..jobs.intake import posting_from_text
from ..jobs.links import PASTE_INSTEAD, link_in, posting_from_link, site_name
from ..jobs.monitor import run_monitor
from ..jobs.postings import Posting
from ..jobs.review_runner import (DRAFT_MODEL_TIMEOUT, ReviewBusy, answer_review, make_review_context,
                                  retry_review, should_draft, start_review, waiting_review)
from ..jobs.store import insert_into_postings, update_posting_assessment
from ..profile.evidence import load_profile
from ..profile.sync import sync_profile
from .telegram import format_text, parse_review_button, review_buttons

TOKEN = get_env_variable("TELEGRAM_BOT_TOKEN")
# Everything read from .env is a string, but Telegram chat IDs are ints. filters.Chat
# compares them as given, so a string ID never matches and every message is ignored.
CHAT_ID = int(get_env_variable("TELEGRAM_CHAT_ID", "0"))

# Messages from any other chat match no handler, so strangers get no reply at all.
OWNER_ONLY = filters.Chat(chat_id=CHAT_ID)

# Shorter than this is a chat message ("hi"), not a job posting; don't spend a model call on it.
MIN_POSTING_LENGTH = 200

# Keys in context.user_data (the bot's per-user memory, kept while the bot runs):
REVISING = "revising"   # {"identity", "version"} of the draft you are writing feedback for
FAILED = "failed"       # identity of the last run that stopped with an error, for /retry

# Key in context.bot_data: True while a /search runs, so a second /search doesn't start another.
SEARCHING = "searching"


def build_bot() -> Application:
    if not TOKEN or not CHAT_ID:
        raise ValueError("Set TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID in .env")

    print("starting bot...")
    app = ApplicationBuilder().token(TOKEN).build()

    # Load once at start-up and keep in bot_data, so every message reuses them.
    # /sync refreshes the evidence while the bot runs.
    model = create_chat_model(timeout=DRAFT_MODEL_TIMEOUT)
    evidence = load_profile(DEFAULT_EVIDENCE_DIR)
    app.bot_data["model"] = model
    app.bot_data["evidence"] = evidence
    app.bot_data["review_context"] = make_review_context(model, evidence)  # also reads evidence/contact.json

    app.add_handler(CommandHandler("start", start_command, filters=OWNER_ONLY))
    app.add_handler(CommandHandler("shutdown", shutdown_bot, filters=OWNER_ONLY))
    app.add_handler(CommandHandler("retry", retry_command, filters=OWNER_ONLY))
    app.add_handler(CommandHandler("cancel", cancel_command, filters=OWNER_ONLY))
    app.add_handler(CommandHandler("sync", sync_command, filters=OWNER_ONLY))
    app.add_handler(CommandHandler("search", search_command, filters=OWNER_ONLY))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND & OWNER_ONLY, handle_posting))
    # Button taps arrive as "callback queries", not messages. This handler has no chat filter,
    # so handle_review_button checks the chat itself.
    app.add_handler(CallbackQueryHandler(handle_review_button))
    app.add_error_handler(error_handler)

    return app


async def error_handler(update: Optional[Update], context: ContextTypes.DEFAULT_TYPE) -> None:
    print(f"Error while handling an update: {context.error}")


async def start_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.effective_message.reply_text(
        "Paste a job posting, or send a Greenhouse, Lever, Ashby or MyCareersFuture link, and I'll assess it "
        "against your profile and draft a resume if it fits.\n"
        "/search runs a job search now. /sync refreshes your profile.")


def reload_evidence(bot_data: dict) -> int:
    """Point the bot at the evidence files as they are now. Returns how many items there are."""
    evidence = load_profile(DEFAULT_EVIDENCE_DIR)
    bot_data["evidence"] = evidence                  # used to assess the next pasted job
    bot_data["review_context"].evidence = evidence   # used by the next resume draft or revision
    return len(evidence)


def sync_and_reload(bot_data: dict) -> int:
    """Refresh the evidence files, then point the bot at the new evidence. Returns how many items there are.

    Blocking (network + file work), so the handler runs it in a thread.
    """
    sync_profile(bot_data["model"])
    return reload_evidence(bot_data)


async def search_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Start a job search in the background and return at once.

    The bot handles one update at a time, so awaiting a search here (up to half an hour on a
    big run) would hold back every button tap until it finished. create_task runs it next to
    the bot instead, and the progress messages arrive while you keep using the buttons.
    """
    if context.bot_data.get(SEARCHING):
        await update.effective_message.reply_text("A search is already running; its progress messages will keep coming.")
        return
    context.bot_data[SEARCHING] = True
    await update.effective_message.reply_text("Starting a search of the job boards...")
    context.application.create_task(run_search(update, context), update=update)


async def run_search(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """The background part of /search: one monitor run in a thread, then the bot reloads the evidence it synced."""
    try:
        await asyncio.to_thread(run_monitor, quiet_when_nothing_new=False)  # sends its own progress messages
        await asyncio.to_thread(reload_evidence, context.bot_data)          # the run synced your profile first
    except Exception as e:
        print(f"Search failed: {e!r}")
        await update.effective_message.reply_text(f"Search failed: {e!r}")
    finally:
        context.bot_data[SEARCHING] = False


async def sync_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.effective_message.reply_text("Syncing your profile...")
    try:
        count = await asyncio.to_thread(sync_and_reload, context.bot_data)
    except Exception as e:
        await update.effective_message.reply_text(f"Sync failed, still using the old profile: {e!r}")
        return
    await update.effective_message.reply_text(f"Profile updated: {count} evidence items. New drafts will use it.")


async def shutdown_bot(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.effective_message.reply_text("Shutting down the bot...")
    context.application.stop_running()


def assess_and_save(model, evidence, posting: Posting) -> Assessment:
    """Score one posting against the evidence (one model call) and save both to the postings table."""
    assessment = assess(model, posting, evidence)
    with open_connection() as connection:
        insert_into_postings(connection, posting)
        update_posting_assessment(connection=connection, identity=posting.identity,
                                  status="assessed", assessment=assessment)
    return assessment


def assess_pasted_text(model, evidence, text: str, message_id: int) -> tuple[Posting, Assessment]:
    """A pasted posting: one model call reads title, company, location and link out of the text."""
    posting = posting_from_text(model, text, message_id)
    return posting, assess_and_save(model, evidence, posting)


def assess_link(model, evidence, url: str) -> tuple[Posting, Assessment] | None:
    """A job link: read from the site's job feed. None if the site has no feed we may read."""
    posting = posting_from_link(url)
    if posting is None:
        return None
    return posting, assess_and_save(model, evidence, posting)


async def handle_posting(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Telegram calls this for every text message from the owner's chat."""
    message = update.effective_message          # what just happened: the incoming message
    print(f"received {len(message.text)} characters")

    # If you just tapped "Request changes", this message is your feedback, not a new posting.
    revising = context.user_data.pop(REVISING, None)
    if revising:
        await handle_feedback(message, context, revising)
        return

    model, evidence = context.bot_data["model"], context.bot_data["evidence"]
    url = link_in(message.text)
    if url:  # just a link: read the job from the site's feed
        work = partial(assess_link, model, evidence, url)
    elif len(message.text) < MIN_POSTING_LENGTH:
        await message.reply_text("That looks too short to be a job posting. Paste the full posting text, "
                                 "or send just its link.")
        return
    else:
        work = partial(assess_pasted_text, model, evidence, message.text, message.message_id)

    await message.reply_text("Assessing, this takes about a minute...")
    try:
        # The work is ordinary blocking code (it waits about a minute on the model).
        # to_thread runs it on a helper thread, so the bot's event loop isn't frozen meanwhile.
        result = await asyncio.to_thread(work)
    except Exception as error:
        print(f"Could not assess message {message.message_id}: {error!r}")
        hint = " The job may have been taken down." if url else " Try again in a moment."
        await message.reply_text(f"Sorry, I couldn't assess that ({type(error).__name__}).{hint}")
        return
    if result is None:
        await message.reply_text(PASTE_INSTEAD.format(site=site_name(url)))
        return
    posting, assessment = result

    await message.reply_text(format_text(posting, assessment))

    if not should_draft(assessment):
        await message.reply_text("Not drafting a resume: the verdict is skip or you're not eligible.")
        return

    await message.reply_text("Drafting a resume, this takes 2 to 5 minutes...")
    await run_review_step(message, context, posting.identity, start_review,
                          context.bot_data["review_context"], posting, assessment)


async def handle_review_button(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Telegram calls this when you tap Approve, Request changes or Decline under a resume."""
    query = update.callback_query
    await query.answer()  # tells Telegram the tap was received (stops the button's loading spinner)
    if update.effective_chat is None or update.effective_chat.id != CHAT_ID:
        return  # not the owner's chat: ignore

    action, version, identity = parse_review_button(query.data)
    waiting = await asyncio.to_thread(waiting_review, identity)
    if waiting is None or waiting["version"] != version:
        await query.message.reply_text(
            "That draft is no longer waiting for an answer: it was already answered or a newer version was sent.")
        return

    # Remove the buttons from this draft so they can't be tapped twice.
    await query.edit_message_reply_markup(reply_markup=None)

    if action == "revise":
        context.user_data[REVISING] = {"identity": identity, "version": version}
        await query.message.reply_text(
            "What should change? Reply with your feedback, or send /cancel to keep this draft.")
        return

    if not await run_review_step(query.message, context, identity, answer_review,
                                 context.bot_data["review_context"], identity, action):
        return  # it failed; run_review_step already told you and offered /retry
    if action == "approve":
        await query.message.reply_text(
            f"Approved resume v{version}. Apply here: {waiting['posting']['url']}\n"
            "Use the PDF above. Its file is also saved in the resumes folder.")
    else:
        await query.message.reply_text("Declined. I won't send anything more about this job.")


async def handle_feedback(message, context: ContextTypes.DEFAULT_TYPE, revising: dict) -> None:
    """Your reply after "Request changes": draft the next version with it."""
    identity, version = revising["identity"], revising["version"]
    waiting = await asyncio.to_thread(waiting_review, identity)
    if waiting is None or waiting["version"] != version:
        await message.reply_text("That draft is no longer waiting for changes, so I ignored this message.")
        return

    await message.reply_text(f"Redrafting with your feedback (v{version + 1}), this takes 2 to 5 minutes...")
    await run_review_step(message, context, identity, answer_review,
                          context.bot_data["review_context"], identity, "revise", message.text)


async def run_review_step(message, context: ContextTypes.DEFAULT_TYPE, identity: str, step, *args) -> bool:
    """Run one blocking review step on a helper thread. Returns False (and tells you) if it failed."""
    try:
        await asyncio.to_thread(step, *args)
        context.user_data.pop(FAILED, None)
        return True
    except ReviewBusy:
        # Not a failure: a search (here or in the monitor) is drafting this job right now.
        await message.reply_text("A search is working on this job right now; its resume will arrive "
                                 "with buttons when ready. Try again after that.")
        return False
    except Exception as error:
        print(f"Review step {step.__name__} failed for {identity}: {error!r}")
        context.user_data[FAILED] = identity
        await message.reply_text(
            f"Sorry, that failed ({type(error).__name__}). Send /retry to try again from where it stopped.")
        return False


async def retry_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    identity = context.user_data.get(FAILED)
    if not identity:
        await update.effective_message.reply_text("Nothing to retry.")
        return
    await update.effective_message.reply_text("Retrying, this takes 2 to 5 minutes...")
    await run_review_step(update.effective_message, context, identity, retry_review,
                          context.bot_data["review_context"], identity)


async def cancel_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Stop waiting for feedback and show the buttons for that draft again."""
    revising = context.user_data.pop(REVISING, None)
    if not revising:
        await update.effective_message.reply_text("Nothing to cancel.")
        return
    buttons = review_buttons(revising["identity"], revising["version"])
    keyboard = InlineKeyboardMarkup([[InlineKeyboardButton(label, callback_data=data) for label, data in buttons]])
    await update.effective_message.reply_text(
        f"OK, keeping resume v{revising['version']}. Choose again:", reply_markup=keyboard)


def main() -> None:
    """Start the bot and keep it running until /shutdown or Ctrl-C."""
    setup_database()  # a fresh database needs no manual init step
    # "callback_query" is needed for button taps; without it Telegram never sends them to the bot.
    build_bot().run_polling(allowed_updates=["message", "callback_query"])


if __name__ == "__main__":
    main()
