"""A fake Anthropic Messages API, for the model call through the gateway (in-process, over a
socket, and the agent image's smoke test, tests/agent_smoke.py) and for Settings → Model's check.

Its script: the first call answers with a `write_todos` tool call (a Plan), the next with a
final text. A question with "keep going" in it never ends: every call writes the Plan again (for
the per-Task budget). One with "hand over" in it hands a part to a Subagent (`PART`), which reports
back at once. It remembers every request's key, so a test can check the gateway added the
Owner's and never passed the agent's. With no `expected_key` it takes any key, except one with
"refused" in it (refused as Claude refuses a revoked key) or "no-credit" (an account out of
credit). Each answer reports `usage`.

It also answers the app's routing question (`qbot.model.routing`), recorded apart in
`classifications`: "routine", or "harder" for a message with `HARDER` in it or when `verdict` says
so; with `classifier_fails` set it answers that question with a server error.
"""

import json
import socket
import threading
import time
from collections.abc import Generator, Iterator
from contextlib import contextmanager
from typing import Any, cast

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse

from qbot.model.routing import CLASSIFY_SYSTEM

ANSWER = "The gateway works: this answer came from the fake model server."
KEEP_GOING = "keep going"
HAND_OVER = "hand over"
# What the Subagent is asked, and what it reports.
PART = "Read the long thread."
REPORT = "The thread settles on Tuesday."
NO_CREDIT = (
    "Your credit balance is too low to access the Anthropic API. Please go to Plans & Billing "
    "to upgrade or purchase credits."
)
PLAN = [{"content": "Answer through the gateway", "status": "in_progress"}]
# A message with this in it is one the fake calls harder.
HARDER = "[harder]"
CLASSIFY_USAGE = {"input_tokens": 20, "output_tokens": 1}


def _is_tool_result(block: Any) -> bool:
    return isinstance(block, dict) and cast(dict[str, Any], block).get("type") == "tool_result"


def _text(content: Any) -> str:
    if isinstance(content, str):
        return content
    blocks: list[Any] = content if isinstance(content, list) else []  # pyright: ignore[reportUnknownVariableType]
    return " ".join(
        str(cast(dict[str, Any], b).get("text", "")) for b in blocks if isinstance(b, dict)
    )


class FakeAnthropic:
    def __init__(
        self, expected_key: str | None = None, *, usage: dict[str, int] | None = None
    ) -> None:
        self.expected_key = expected_key
        self.usage = usage or {"input_tokens": 10, "output_tokens": 5}
        self.keys: list[str | None] = []
        self.betas: list[str | None] = []
        self.bodies: list[dict[str, Any]] = []
        self.classifications: list[dict[str, Any]] = []
        self.verdict = "routine"
        self.classifier_fails = False
        self.app = FastAPI()
        self.app.post("/v1/messages")(self._messages)
        self.app.post("/v1/messages/count_tokens")(self._count)

    async def _count(self, request: Request) -> Response:
        return JSONResponse({"input_tokens": 10})

    def _content(self, body: dict[str, Any]) -> tuple[list[dict[str, Any]], str]:
        last: Any = body["messages"][-1]["content"]
        blocks: list[Any] = last if isinstance(last, list) else []  # pyright: ignore[reportUnknownVariableType]
        answered = any(_is_tool_result(block) for block in blocks)
        first = _text(body["messages"][0]["content"])
        if answered and KEEP_GOING not in first:
            return [{"type": "text", "text": ANSWER}], "end_turn"
        if PART in first:
            return [{"type": "text", "text": REPORT}], "end_turn"
        if HAND_OVER in first:
            part = {
                "type": "tool_use",
                "id": f"toolu_{len(self.bodies)}",
                "name": "task",
                "input": {"description": PART, "subagent_type": "general-purpose"},
            }
            return [part], "tool_use"
        call = {
            "type": "tool_use",
            "id": f"toolu_{len(self.bodies)}",
            "name": "write_todos",
            "input": {"todos": PLAN},
        }
        return [call], "tool_use"

    def _refusal(self, key: str | None) -> Response | None:
        refused = key != self.expected_key if self.expected_key is not None else not key
        if refused or "refused" in (key or ""):
            error = {"type": "authentication_error", "message": "invalid x-api-key"}
            return JSONResponse({"type": "error", "error": error}, status_code=401)
        if "no-credit" in (key or ""):
            error = {"type": "invalid_request_error", "message": NO_CREDIT}
            return JSONResponse({"type": "error", "error": error}, status_code=400)
        return None

    def _classify(self, body: dict[str, Any]) -> Response:
        self.classifications.append(body)
        if self.classifier_fails:
            error = {"type": "api_error", "message": "Internal server error"}
            return JSONResponse({"type": "error", "error": error}, status_code=500)
        asked = _text(body["messages"][-1]["content"])
        verdict = "harder" if HARDER in asked else self.verdict
        return JSONResponse(
            {
                "id": f"msg_c{len(self.classifications)}",
                "type": "message",
                "role": "assistant",
                "model": body["model"],
                "content": [{"type": "text", "text": verdict}],
                "stop_reason": "end_turn",
                "stop_sequence": None,
                "usage": dict(CLASSIFY_USAGE),
            }
        )

    async def _messages(self, request: Request) -> Response:
        key = request.headers.get("x-api-key")
        self.keys.append(key)
        self.betas.append(request.headers.get("anthropic-beta"))
        refusal = self._refusal(key)
        if refusal is not None:
            return refusal
        body = await request.json()
        if body.get("system") == CLASSIFY_SYSTEM:
            return self._classify(body)
        self.bodies.append(body)
        content, stop = self._content(body)
        message = {
            "id": f"msg_{len(self.bodies)}",
            "type": "message",
            "role": "assistant",
            "model": body["model"],
            "content": content,
            "stop_reason": stop,
            "stop_sequence": None,
            "usage": dict(self.usage),
        }
        if not body.get("stream"):
            return JSONResponse(message)
        return StreamingResponse(_events(message), media_type="text/event-stream")


def _sse(kind: str, data: dict[str, Any]) -> str:
    return f"event: {kind}\ndata: {json.dumps({'type': kind, **data})}\n\n"


def _events(message: dict[str, Any]) -> Iterator[str]:
    usage = message["usage"]
    started: dict[str, Any] = {
        **message,
        "content": [],
        "stop_reason": None,
        "usage": {**usage, "output_tokens": 1},
    }
    yield _sse("message_start", {"message": started})
    for index, block in enumerate(message["content"]):
        if block["type"] == "text":
            yield _sse(
                "content_block_start",
                {"index": index, "content_block": {"type": "text", "text": ""}},
            )
            delta = {"type": "text_delta", "text": block["text"]}
        else:
            start: dict[str, Any] = {**block, "input": {}}
            yield _sse("content_block_start", {"index": index, "content_block": start})
            delta = {"type": "input_json_delta", "partial_json": json.dumps(block["input"])}
        yield _sse("content_block_delta", {"index": index, "delta": delta})
        yield _sse("content_block_stop", {"index": index})
    stop = {"stop_reason": message["stop_reason"], "stop_sequence": None}
    yield _sse("message_delta", {"delta": stop, "usage": {"output_tokens": usage["output_tokens"]}})
    yield _sse("message_stop", {})


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@contextmanager
def serving(app: Any, *, host: str = "127.0.0.1", port: int | None = None) -> Generator[int]:
    """Serves `app` with uvicorn in a thread; yields its port."""
    port = port or free_port()
    server = uvicorn.Server(uvicorn.Config(app, host=host, port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    while not server.started:
        if time.monotonic() > deadline:
            raise RuntimeError("The test server didn't start.")
        time.sleep(0.01)
    try:
        yield port
    finally:
        server.should_exit = True
        thread.join(timeout=10)
