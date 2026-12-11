"""The one place that builds chat models.

Every caller (the LinkedIn importer, graph nodes, evals) asks this module for a
LangChain ``BaseChatModel`` and never imports a provider SDK itself.

Inference is hosted: the app is meant for a small home server, which cannot serve a
model. OpenCode Go speaks the OpenAI Chat Completions protocol, so its model is
a ``ChatOpenAI`` pointed at OpenCode's ``base_url``. To add another provider,
write a ``create_<name>_model`` function, add it to ``_FACTORIES`` and to
``ModelProvider``, and select it with ``MODEL_PROVIDER``.

Whatever a caller sends here (profile text, evidence, postings) leaves the
machine and goes to the provider.
"""

from typing import Any, Literal, get_args
from uuid import uuid4

from langchain_core.language_models import BaseChatModel
from langchain_openai import ChatOpenAI

from .environment import get_env_variable

ModelProvider = Literal["opencode"]

OPENCODE_BASE_URL = "https://opencode.ai/inference/go/openai/v1"
USER_AGENT = "agents-2-lang/0.1"


def create_opencode_model(session_id: str | None = None, **overrides: Any) -> BaseChatModel:
    """Chat model on OpenCode Go.

    OpenCode rejects requests without an ``x-opencode-session`` header. Pass a
    ``session_id`` to group related calls (e.g. one graph run); otherwise each
    model gets a fresh one.
    """
    api_key = get_env_variable("OPENCODE_API_KEY", "")
    if not api_key:
        raise ValueError("OPENCODE_API_KEY is not set, so the opencode provider is unavailable.")

    headers = {
        "User-Agent": USER_AGENT,
        "x-opencode-session": f"ses_{session_id or uuid4().hex}",
    }

    settings: dict[str, Any] = {
        "model": get_env_variable("OPENCODE_MODEL", "deepseek-v4.1-flash"),
        "base_url": OPENCODE_BASE_URL,
        "api_key": api_key,
        "temperature": 0,
        "timeout": get_env_variable("OPENCODE_TIMEOUT", 60.0),
        # The OpenAI client retries connection errors, 429s and 5xx responses itself.
        "max_retries": 2,
        "default_headers": headers,
    }
    return ChatOpenAI(**(settings | overrides))


_FACTORIES = {
    "opencode": create_opencode_model,
}


def create_chat_model(provider: ModelProvider | None = None, **overrides: Any) -> BaseChatModel:
    """Build the chat model for ``provider``, or for ``MODEL_PROVIDER`` (default ``opencode``).

    ``overrides`` go to the provider factory, e.g. ``model="..."``, ``timeout=300``
    or ``session_id="..."``.
    """
    name = provider or get_env_variable("MODEL_PROVIDER", "opencode")
    if name not in _FACTORIES:
        raise ValueError(
            f"Unknown model provider {name!r}. Expected one of: {', '.join(get_args(ModelProvider))}."
        )
    return _FACTORIES[name](**overrides)
