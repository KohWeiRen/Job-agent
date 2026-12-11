import json
import time
from pathlib import Path

import requests

from ..infrastructure.environment import get_env_variable
from ..jobs.postings import Posting
from ..jobs.assessment import Assessment

SEND_URL = "https://api.telegram.org/bot{token}/sendMessage"
DOCUMENT_URL = "https://api.telegram.org/bot{token}/sendDocument"
MAX_LENGTH = 4096
MAX_CAPTION_LENGTH = 1024  # Telegram's limit for the text under a file
BULLET_LENGTH = 130        # characters per bullet in a review caption
WHY_BULLETS = 2            # reasons shown in a review caption (the gaps get the rest of the room)
MAX_CALLBACK_BYTES = 64     # Telegram's limit for a button's hidden callback_data

# The three review buttons: (label shown to you, action sent back to the bot).
REVIEW_ACTIONS = [("Approve", "approve"), ("Request changes", "revise"), ("Decline", "decline")]


def _telegram_settings() -> tuple[str, str]:
    token = get_env_variable("TELEGRAM_BOT_TOKEN")
    chat_id = get_env_variable("TELEGRAM_CHAT_ID")
    if not token or not chat_id:
        raise ValueError("Set TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID in .env")
    return token, chat_id


def review_buttons(identity: str, version: int) -> list[tuple[str, str]]:
    """The three buttons for one draft, as (label, callback_data) pairs.

    callback_data is "action|version|identity", e.g. "approve|2|greenhouse:4001215201".
    The version lets the bot ignore a tap on an old draft after a newer one was sent.
    """
    buttons = [(label, f"{action}|{version}|{identity}") for label, action in REVIEW_ACTIONS]
    for _label, data in buttons:
        if len(data.encode("utf-8")) > MAX_CALLBACK_BYTES:
            raise ValueError(f"Button data is longer than Telegram allows: {data!r}")
    return buttons


def parse_review_button(data: str) -> tuple[str, int, str]:
    """The reverse of review_buttons: "approve|2|greenhouse:42" -> ("approve", 2, "greenhouse:42")."""
    action, version, identity = data.split("|", 2)  # identity may contain ':' but never '|'
    return action, int(version), identity


def send_document(pdf_path: str | Path, caption: str, buttons: list[tuple[str, str]] | None = None) -> None:
    """Send a file (the resume PDF) to the owner's chat, with an optional row of buttons under it."""
    token, chat_id = _telegram_settings()
    data = {"chat_id": chat_id, "caption": caption[:MAX_CAPTION_LENGTH]}
    if buttons:
        keyboard = [[{"text": label, "callback_data": callback} for label, callback in buttons]]
        data["reply_markup"] = json.dumps({"inline_keyboard": keyboard})

    time.sleep(1)  # stay well under Telegram's rate limit
    pdf_path = Path(pdf_path)
    with open(pdf_path, "rb") as file:
        response = requests.post(DOCUMENT_URL.format(token=token), data=data,
                                 files={"document": (pdf_path.name, file, "application/pdf")}, timeout=60)
    # The token is part of the URL, so never print the request or use raise_for_status() here.
    if not response.ok:
        raise RuntimeError(f"Telegram document send failed: {response.status_code} {response.text[:200]}")


def _shorten(text: str, limit: int) -> str:
    """text cut to at most limit characters, ending in "…" when it was cut."""
    return text if len(text) <= limit else text[:limit - 1].rstrip() + "…"


def review_caption(version: int, posting: Posting, assessment: Assessment, feedback: str | None = None) -> str:
    """The caption under each resume PDF: the job, how well you fit it, and the gaps, in one message.

    Telegram allows only 1024 characters under a file (4096 for plain text), so this is a condensed
    format_text: the top lines always go in, each bullet is cut to BULLET_LENGTH, "Why" keeps its
    best WHY_BULLETS, and gaps are added while they fit. A count says how many gaps were left out.
    """
    lines = [f"Resume v{version}: {assessment.score}/10 {assessment.verdict.upper()}"]
    if feedback:
        lines.append(f"Changes you asked for: {_shorten(feedback, 200)}")
    lines += [
        "",
        f"{posting.title}",
        f"{posting.company} · {posting.location or 'location not given'}",
        posting.url,
        f"Eligible from Singapore: {assessment.eligibility}",
        "",
        "Why:", *[f"• {_shorten(r, BULLET_LENGTH)}" for r in assessment.reasons[:WHY_BULLETS]],
    ]
    text = "\n".join(lines)

    if assessment.gaps:
        text += "\n\nGaps:"
        for shown, gap in enumerate(assessment.gaps):
            line = f"\n• {_shorten(gap, BULLET_LENGTH)}"
            left_out = len(assessment.gaps) - shown
            more = f"\n(+{left_out - 1} more)" if left_out > 1 else ""
            # Room for this gap, plus the "(+N more)" note if gaps are still left after it?
            if len(text) + len(line) + len(more) > MAX_CAPTION_LENGTH:
                text += f"\n(+{left_out} more)"
                break
            text += line

    return _shorten(text, MAX_CAPTION_LENGTH)  # only matters if the top lines alone are too long


def send_review(identity: str, version: int, pdf_path: str, posting: Posting, assessment: Assessment,
                feedback: str | None = None) -> None:
    """Send one resume draft for review: one message with the PDF, the job details and the three buttons."""
    caption = review_caption(version, posting, assessment, feedback)
    send_document(pdf_path, caption, review_buttons(identity, version))


def send_text(text: str) -> None:
    token, chat_id = _telegram_settings()
    time.sleep(1) # sleep to not get rate limited by telegram
    
    for start in range(0, len(text), MAX_LENGTH):
        response = requests.post(
            SEND_URL.format(token=token),
            json={"chat_id": chat_id, "text": text[start:start + MAX_LENGTH], "disable_web_page_preview": True},
            timeout=30
        )
        if not response.ok:
            raise RuntimeError(f"Telegram send failed: {response.status_code} {response.text[:200]}")
        
        
def format_text(posting: Posting, assessment: Assessment) -> str:
    lines = [
        f"{assessment.score}/10 {assessment.verdict.upper()}: {posting.title}",
        f"{posting.company} · {posting.location or 'location not given'}",
        posting.url,
        f"Eligible from Singapore: {assessment.eligibility} ({assessment.eligibility_reason})",
        "",
        "Why:", *[f"• {r}" for r in assessment.reasons[:3]],
    ]
    if assessment.gaps:
        lines += ["", "Gaps:", *[f"• {g}" for g in assessment.gaps]]
    return "\n".join(lines)