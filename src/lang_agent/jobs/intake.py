"""Turn a job posting pasted as plain text (e.g. into Telegram) into a Posting."""

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import BaseModel, ConfigDict, Field

from .postings import Posting

PASTED_URL_FALLBACK = "(pasted in Telegram)"

EXTRACTION_PROMPT = (
    "You are given the text of one job posting that a person copied and pasted. "
    "Extract the job title, the hiring company, the location as written, and the link to the posting. "
    "Copy them from the text; do not invent anything. "
    "Use null for the location or the link if the text does not contain one. "
    "If the company is not named, use \"Unknown company\"."
)


class PastedPostingFields(BaseModel):
    """The few fields a pasted posting does not give us in a structured way."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    title: str = Field(min_length=1)
    company: str = Field(min_length=1)
    location: str | None = None
    url: str | None = None


def posting_from_text(model: BaseChatModel, text: str, message_id: int) -> Posting:
    """Ask the model for title, company, location and link; the pasted text is the description."""
    extractor = model.with_structured_output(PastedPostingFields)
    result = extractor.invoke([SystemMessage(EXTRACTION_PROMPT), HumanMessage(text)])
    fields = PastedPostingFields.model_validate(result)

    return Posting(
        source="telegram",
        external_id=str(message_id),  # Telegram message IDs are unique within the chat
        company=fields.company,
        title=fields.title,
        url=fields.url or PASTED_URL_FALLBACK,
        location=fields.location,
        description=text,
    )
