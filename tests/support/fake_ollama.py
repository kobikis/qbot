"""A fake Ollama: its model list, a model's details and chat, as Ollama answers them.

It has two models on "this Mac" (qwen3:8b, which can use tools, and llama3.2:latest, which
can't) and one cloud model, which a check must leave out. Its chat writes the Plan first, then
answers once it has a tool result, streaming NDJSON as Ollama does, with token counts on the last
line. It remembers every chat body, so a test can check the model and `num_ctx` it was sent.
"""

import json
from collections.abc import Iterator
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse

ANSWER = "Ollama answered: this came from the fake local model."
PLAN = [{"content": "Answer on the local model", "status": "in_progress"}]

MODELS: dict[str, dict[str, Any]] = {
    "qwen3:8b": {
        "capabilities": ["completion", "tools"],
        "model_info": {"general.architecture": "qwen3", "qwen3.context_length": 40960},
    },
    "llama3.2:latest": {
        "capabilities": ["completion"],
        "model_info": {"general.architecture": "llama", "llama.context_length": 8192},
    },
    "gpt-oss:120b-cloud": {
        "capabilities": ["completion", "tools"],
        "remote_host": "https://ollama.com:443",
        "model_info": {},
    },
}


class FakeOllama:
    def __init__(self) -> None:
        self.chats: list[dict[str, Any]] = []
        self.app = FastAPI()
        self.app.get("/api/tags")(self._tags)
        self.app.post("/api/show")(self._show)
        self.app.post("/api/chat")(self._chat)

    async def _tags(self) -> Response:
        models: list[dict[str, Any]] = []
        for name, details in MODELS.items():
            entry: dict[str, Any] = {"name": name, "model": name}
            if "remote_host" in details:
                entry["remote_host"] = details["remote_host"]
            models.append(entry)
        return JSONResponse({"models": models})

    async def _show(self, request: Request) -> Response:
        body = await request.json()
        details = MODELS.get(body.get("model", ""))
        if details is None:
            return JSONResponse({"error": "model not found"}, status_code=404)
        return JSONResponse(details)

    async def _chat(self, request: Request) -> Response:
        body: dict[str, Any] = await request.json()
        self.chats.append(body)
        if body.get("model") not in MODELS:
            return JSONResponse({"error": "model not found"}, status_code=404)
        messages: list[dict[str, Any]] = body.get("messages", [])
        if any(m.get("content") == "Reply with the word OK." for m in messages):
            message: dict[str, Any] = {"role": "assistant", "content": "OK"}
        elif any(m.get("role") == "tool" for m in messages):
            message = {"role": "assistant", "content": ANSWER}
        else:
            call = {"function": {"name": "write_todos", "arguments": {"todos": PLAN}}}
            message = {"role": "assistant", "content": "", "tool_calls": [call]}
        if body.get("stream") is False:
            return JSONResponse(_last(body["model"], message))
        return StreamingResponse(_lines(body["model"], message), media_type="application/x-ndjson")


def _last(model: str, message: dict[str, Any]) -> dict[str, Any]:
    return {
        "model": model,
        "created_at": "2026-12-19T09:00:00Z",
        "message": message,
        "done": True,
        "done_reason": "stop",
        "prompt_eval_count": 120,
        "eval_count": 30,
    }


def _lines(model: str, message: dict[str, Any]) -> Iterator[str]:
    yield json.dumps({"model": model, "message": message, "done": False}) + "\n"
    yield json.dumps(_last(model, {"role": "assistant", "content": ""})) + "\n"
