"""What qbot may run on, and the rules for each choice, in the Owner's words.

- **Claude:** a routine model and a model for harder requests, each one of `CLAUDE_MODELS`, with
  a per-Task budget in dollars and whole cents (and a monthly limit, `qbot.model.monthly`).
  `PRICES` turn a model call's usage into its estimated cost (Anthropic's list prices, per
  million tokens).
- **Ollama:** an address on this Mac's loopback (plain http, a host and port only) and a model
  that runs here, never one of Ollama's cloud models.

Ported from software-factory's `assistant-models.ts` and `local-model.ts`. The words never repeat
a refused value.
"""

import math
import re
from dataclasses import dataclass
from typing import Literal
from urllib.parse import urlsplit


@dataclass(frozen=True)
class ClaudeModel:
    id: str
    label: str
    note: str


CLAUDE_MODELS = (
    ClaudeModel("claude-haiku-5-5", "Haiku 5.5", "Fastest and cheapest, for quick lookups"),
    ClaudeModel("claude-sonnet-5-6", "Sonnet 5.6", "Balanced: good answers at a moderate cost"),
    ClaudeModel("claude-opus-5-5", "Opus 5.5", "Most capable, but slower and the most expensive"),
)
CLAUDE_MODEL_IDS = tuple(model.id for model in CLAUDE_MODELS)
# Most work runs on the routine model; harder requests on the other (`qbot.model.routing`).
DEFAULT_ROUTINE_MODEL = "claude-haiku-5-5"
DEFAULT_HARDER_MODEL = "claude-sonnet-5-6"
# The key check's model: one token back from it costs a fraction of a cent.
CHECK_MODEL = "claude-haiku-5-5"
# The effort of a Task that isn't an everyday one (`qbot.model.routing`), for a model whose own
# default is lower than such a Task needs: Sonnet 5.6's is medium, where Sonnet 5.5's was high.
FULL_EFFORT: dict[str, Literal["low", "medium", "high"]] = {"claude-sonnet-5-6": "high"}


@dataclass(frozen=True)
class Price:
    """US dollars per million tokens. A 5-minute cache write is 1.25 times the input price."""

    input: float
    output: float
    cache_read: float

    @property
    def cache_write(self) -> float:
        return self.input * 1.25


PRICES = {
    "claude-sonnet-5-6": Price(input=2.0, output=10.0, cache_read=0.10),
    # No longer offered: for a Task that started on it and resumes.
    "claude-sonnet-5-5": Price(input=2.0, output=10.0, cache_read=0.10),
    "claude-opus-5-5": Price(input=4.0, output=20.0, cache_read=0.20),
    "claude-haiku-5-5": Price(input=0.10, output=0.50, cache_read=0.01),
}

BUDGET_MIN_USD = 0.05
BUDGET_MAX_USD = 20.0
BUDGET_DEFAULT_USD = 1.0

DEFAULT_OLLAMA_URL = "http://127.0.0.1:11434"
LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
# How much of a local model's context qbot uses: more costs the Mac memory and time.
MAX_OLLAMA_CONTEXT = 32_768
# When Ollama doesn't say a model's context size.
FALLBACK_OLLAMA_CONTEXT = 8_192
MIN_OLLAMA_CONTEXT = 2_048

_OLLAMA_MODEL = re.compile(r"^[A-Za-z0-9][\w.\-/]{0,150}(:[\w.\-]{1,80})?$")
_CLOUD_MODEL = re.compile(r"(^|[:-])cloud$", re.IGNORECASE)


def claude_label(model_id: str) -> str:
    for model in CLAUDE_MODELS:
        if model.id == model_id:
            return model.label
    return model_id


def claude_model_problem(value: str) -> str | None:
    if value in CLAUDE_MODEL_IDS:
        return None
    *first, last = CLAUDE_MODEL_IDS
    return f"qbot's Claude model is {', '.join(first)} or {last}."


def dollars(usd: float) -> str:
    """ "$1", "$2.50", "$0.05"."""
    return f"${usd:.0f}" if float(usd).is_integer() else f"${usd:.2f}"


def budget_problem(usd: float) -> str | None:
    """Why `usd` can't be the per-Task budget, if it can't: dollars and whole cents, in bounds."""
    if not math.isfinite(usd):
        return "The Task budget is a number of dollars, like 1 or 2.50."
    if usd < BUDGET_MIN_USD or usd > BUDGET_MAX_USD:
        return f"The Task budget is from {dollars(BUDGET_MIN_USD)} to {dollars(BUDGET_MAX_USD)}."
    if abs(usd * 100 - round(usd * 100)) > 1e-9:
        return "The Task budget is in whole cents, like 1 or 2.50."
    return None


ADDRESS_PROBLEM = (
    "Ollama's address must be on this Mac: http on 127.0.0.1, localhost or [::1], "
    "like http://127.0.0.1:11434."
)


def ollama_base(value: str) -> str | None:
    """Ollama's address as a base URL (no trailing slash) if it is plain http on this Mac's
    loopback with nothing but a host and port; None otherwise."""
    try:
        parts = urlsplit(value.strip())
        port = parts.port
    except ValueError:
        return None
    if (
        parts.scheme != "http"
        or parts.hostname not in LOOPBACK_HOSTS
        or parts.username is not None
        or parts.password is not None
        or parts.path not in {"", "/"}
        or parts.query
        or parts.fragment
    ):
        return None
    host = f"[{parts.hostname}]" if parts.hostname == "::1" else parts.hostname
    return f"http://{host}" + (f":{port}" if port is not None else "")


def is_cloud_model(name: str) -> bool:
    """One of Ollama's cloud models, which run on ollama.com: a `cloud` tag or a `-cloud` end."""
    return _CLOUD_MODEL.search(name.strip()) is not None


def ollama_model_problem(value: str) -> str | None:
    if not _OLLAMA_MODEL.match(value):
        return "The local model is a model name as Ollama lists it, like llama3.2 or qwen3:8b."
    if is_cloud_model(value):
        return (
            "That's one of Ollama's cloud models, which sends what it reads to ollama.com. "
            "Pick a model that runs on this Mac."
        )
    return None


def ollama_context(context_length: int | None) -> int:
    """The `num_ctx` qbot gives a local model: its own context size, capped for this Mac."""
    if context_length is None or context_length <= 0:
        return FALLBACK_OLLAMA_CONTEXT
    return max(MIN_OLLAMA_CONTEXT, min(context_length, MAX_OLLAMA_CONTEXT))
