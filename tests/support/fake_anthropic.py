"""A fake Anthropic Messages API on loopback, for the model call through the gateway: the
in-process socket test and the agent image's smoke test (tests/agent_smoke.py).

Its script: the first call answers with a `write_todos` tool call (a Plan), the next with a
final text. It remembers every request's key, so a test can check the gateway added the Owner's
and never passed the agent's.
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

ANSWER = "The gateway works: this answer came from the fake model server."
PLAN = [{"content": "Answer through the gateway", "status": "in_progress"}]


def _is_tool_result(block: Any) -> bool:
    return isinstance(block, dict) and cast(dict[str, Any], block).get("type") == "tool_result"


class FakeAnthropic:
    def __init__(self, expected_key: str) -> None:
        self.expected_key = expected_key
        self.keys: list[str | None] = []
        self.bodies: list[dict[str, Any]] = []
        self.app = FastAPI()
        self.app.post("/v1/messages")(self._messages)
        self.app.post("/v1/messages/count_tokens")(self._count)

    async def _count(self, request: Request) -> Response:
        return JSONResponse({"input_tokens": 10})

    def _content(self, body: dict[str, Any]) -> tuple[list[dict[str, Any]], str]:
        last: Any = body["messages"][-1]["content"]
        blocks: list[Any] = last if isinstance(last, list) else []  # pyright: ignore[reportUnknownVariableType]
        answered = any(_is_tool_result(block) for block in blocks)
        if answered:
            return [{"type": "text", "text": ANSWER}], "end_turn"
        call = {
            "type": "tool_use",
            "id": "toolu_1",
            "name": "write_todos",
            "input": {"todos": PLAN},
        }
        return [call], "tool_use"

    async def _messages(self, request: Request) -> Response:
        self.keys.append(request.headers.get("x-api-key"))
        if request.headers.get("x-api-key") != self.expected_key:
            error = {"type": "authentication_error", "message": "invalid x-api-key"}
            return JSONResponse({"type": "error", "error": error}, status_code=401)
        body = await request.json()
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
            "usage": {"input_tokens": 10, "output_tokens": 5},
        }
        if not body.get("stream"):
            return JSONResponse(message)
        return StreamingResponse(_events(message), media_type="text/event-stream")


def _sse(kind: str, data: dict[str, Any]) -> str:
    return f"event: {kind}\ndata: {json.dumps({'type': kind, **data})}\n\n"


def _events(message: dict[str, Any]) -> Iterator[str]:
    yield _sse("message_start", {"message": {**message, "content": [], "stop_reason": None}})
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
    yield _sse("message_delta", {"delta": stop, "usage": {"output_tokens": 5}})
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
