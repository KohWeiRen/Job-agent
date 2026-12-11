"""Chat model factory tests. Building a client makes no network call."""

import pytest
from langchain_openai import ChatOpenAI

from lang_agent.infrastructure.chat_models import OPENCODE_BASE_URL, create_chat_model


def test_default_provider_is_opencode(monkeypatch):
    monkeypatch.delenv("MODEL_PROVIDER", raising=False)
    monkeypatch.setenv("OPENCODE_API_KEY", "test-key")
    monkeypatch.setenv("OPENCODE_MODEL", "test-model")

    model = create_chat_model()

    assert isinstance(model, ChatOpenAI)
    assert model.model_name == "test-model"
    assert model.openai_api_base == OPENCODE_BASE_URL
    assert model.default_headers["x-opencode-session"].startswith("ses_")  # OpenCode requires it


def test_overrides_and_session_header(monkeypatch):
    monkeypatch.setenv("OPENCODE_API_KEY", "test-key")

    model = create_chat_model("opencode", session_id="abc", timeout=5.0)

    assert model.default_headers["x-opencode-session"] == "ses_abc"
    assert model.request_timeout == 5.0


def test_opencode_without_key_fails_clearly(monkeypatch):
    monkeypatch.setenv("OPENCODE_API_KEY", "")
    with pytest.raises(ValueError, match="OPENCODE_API_KEY"):
        create_chat_model("opencode")


def test_unknown_provider_is_rejected():
    with pytest.raises(ValueError, match="Unknown model provider"):
        create_chat_model("local")
