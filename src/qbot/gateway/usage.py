"""What a Task's model calls used, counted by the gateway from the answers it passes back: tokens,
and on Claude the estimated cost in dollars (`qbot.model.catalog.PRICES`). The per-Task budget is
held against it. The agent can't change it: it never sees these answers before the gateway does.

Claude answers as one JSON object or as server-sent events (`message_start` carries the input
and cache counts, `message_delta` the output so far); Ollama as JSON lines, with its counts on the
last one. Only the first `MAX_METERED_BYTES` of an answer are read for its counts.
"""

import json
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from typing import Any, cast

from qbot.model.catalog import PRICES

MAX_METERED_BYTES = 16 * 1024 * 1024


@dataclass
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    cache_write_tokens: int = 0
    cache_read_tokens: int = 0
    usd: float = 0.0

    @property
    def tokens(self) -> int:
        return (
            self.input_tokens
            + self.output_tokens
            + self.cache_write_tokens
            + self.cache_read_tokens
        )

    def add(self, other: Usage) -> None:
        self.input_tokens += other.input_tokens
        self.output_tokens += other.output_tokens
        self.cache_write_tokens += other.cache_write_tokens
        self.cache_read_tokens += other.cache_read_tokens
        self.usd += other.usd


def _count(value: Any) -> int:
    return value if isinstance(value, int) and value >= 0 else 0


def _claude_counts(usage: Any, into: dict[str, int]) -> None:
    if not isinstance(usage, dict):
        return
    for key in (
        "input_tokens",
        "output_tokens",
        "cache_creation_input_tokens",
        "cache_read_input_tokens",
    ):
        if key in usage:
            into[key] = max(into.get(key, 0), _count(usage[key]))  # pyright: ignore[reportUnknownArgumentType]


def claude_usage(raw: bytes, model: str) -> Usage:
    """The counts in one Claude answer (JSON or server-sent events), priced for `model`."""
    counts: dict[str, int] = {}
    text = raw.decode("utf-8", errors="replace")
    stripped = text.lstrip()
    if stripped.startswith("{"):
        try:
            body: Any = json.loads(stripped)
        except ValueError:
            body = None
        if isinstance(body, dict):
            _claude_counts(body.get("usage"), counts)  # pyright: ignore[reportUnknownMemberType]
    else:
        for line in text.splitlines():
            if not line.startswith("data:"):
                continue
            try:
                event: Any = json.loads(line.removeprefix("data:").strip())
            except ValueError:
                continue
            if not isinstance(event, dict):
                continue
            fields = cast(dict[str, Any], event)
            message: Any = fields.get("message")
            if isinstance(message, dict):
                _claude_counts(cast(dict[str, Any], message).get("usage"), counts)
            _claude_counts(fields.get("usage"), counts)
    usage = Usage(
        input_tokens=counts.get("input_tokens", 0),
        output_tokens=counts.get("output_tokens", 0),
        cache_write_tokens=counts.get("cache_creation_input_tokens", 0),
        cache_read_tokens=counts.get("cache_read_input_tokens", 0),
    )
    price = PRICES.get(model)
    if price is not None:
        usage.usd = (
            usage.input_tokens * price.input
            + usage.output_tokens * price.output
            + usage.cache_write_tokens * price.cache_write
            + usage.cache_read_tokens * price.cache_read
        ) / 1_000_000
    return usage


def ollama_usage(raw: bytes) -> Usage:
    """The counts in one Ollama chat answer (one JSON object, or JSON lines). Free: it is local."""
    usage = Usage()
    for line in raw.decode("utf-8", errors="replace").splitlines():
        try:
            body: Any = json.loads(line)
        except ValueError:
            continue
        if isinstance(body, dict) and body.get("done") is True:  # pyright: ignore[reportUnknownMemberType]
            usage.input_tokens += _count(body.get("prompt_eval_count"))  # pyright: ignore[reportUnknownMemberType]
            usage.output_tokens += _count(body.get("eval_count"))  # pyright: ignore[reportUnknownMemberType]
    return usage


async def metered(
    chunks: AsyncIterator[bytes], count: Callable[[bytes], Usage], add: Callable[[Usage], None]
) -> AsyncIterator[bytes]:
    """Passes `chunks` on unchanged, then adds what they counted, even if the caller stops early."""
    seen = bytearray()
    try:
        async for chunk in chunks:
            if len(seen) < MAX_METERED_BYTES:
                seen += chunk[: MAX_METERED_BYTES - len(seen)]
            yield chunk
    finally:
        add(count(bytes(seen)))
