"""Pasted-posting extraction tests. The model is faked, so nothing leaves the machine."""

from lang_agent.jobs.intake import PASTED_URL_FALLBACK, PastedPostingFields, posting_from_text

PASTED = "Junior Software Engineer at Acme, Singapore (hybrid). You will build internal tools in Python."


class FakeModel:
    """Returns fixed fields and records the prompt."""

    def __init__(self, result):
        self.result = result
        self.messages = None

    def with_structured_output(self, schema, **kwargs):
        assert schema is PastedPostingFields
        return self

    def invoke(self, messages):
        self.messages = messages
        return self.result


def test_pasted_text_becomes_a_telegram_posting():
    model = FakeModel({"title": "Junior Software Engineer", "company": "Acme",
                       "location": "Singapore", "url": None})

    posting = posting_from_text(model, PASTED, message_id=42)

    assert posting.identity == "telegram:42"
    assert posting.title == "Junior Software Engineer"
    assert posting.company == "Acme"
    assert posting.location == "Singapore"
    assert posting.description == PASTED                 # the whole paste is the description
    assert posting.url == PASTED_URL_FALLBACK            # no link in the text
    system, human = model.messages
    assert human.content == PASTED                       # the paste reached the model


def test_link_in_the_paste_is_kept():
    model = FakeModel({"title": "Data Engineer", "company": "Globex",
                       "location": None, "url": "https://example.com/jobs/7"})

    posting = posting_from_text(model, PASTED, message_id=7)

    assert posting.url == "https://example.com/jobs/7"
    assert posting.location is None
