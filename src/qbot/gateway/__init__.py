"""The gateway (ADR-0001): the agent's only way out, part of the app, on a port of its own.

It holds no secret itself: it reads the Owner's from the `SecretStore` when it adds one to a call.
It serves, to a caller with a running Task's key:
- `POST /anthropic/v1/messages` (and `count_tokens`): the model call on Claude, with the Owner's
  key added, until the Task's budget is spent (its own, or what is left of the month's limit);
- `POST /ollama/api/chat`: the model call on Ollama, to Ollama on this Mac, for the Task's model;
- `POST /checkpoints/{get,list,put,writes}`: the agent's checkpointer, for that Task's thread;
- `POST /tools/list`, `POST /tools/call`: qbot's own tools (`qbot.gateway.tools`). A tool marked
  for approval runs only for a call the Owner approved in the Inbox, once (`qbot.inbox`). After a
  private read, other operators' outbound tools are refused for the rest of the Task
  (`qbot.gateway.private_reads`, ADR-0004); both answers say which tools are closed;
- `POST /skills/list`, `POST /skills/read`: the Owner's enabled Skills, and their files one by one
  (`qbot.skills.library`), recording each Skill the Task read.
- `POST /facts`: the Owner's Facts, as the section the agent adds last to its system prompt on
  every run (`qbot.facts.prompt`).
It refuses everything else: other paths, callers without a key, other host names, browsers.

`Gateway.app` is an ASGI app. The service serves it on 127.0.0.1:`QBOT_GATEWAY_PORT` beside the
UI (`qbot.serve`); in tests and `make dev` the in-process agent calls it with no socket.
"""

import asyncio
import inspect
import ipaddress
import json
import logging
import os
import sqlite3
from collections.abc import Awaitable, Callable, Mapping
from pathlib import Path
from typing import Annotated, Any, cast
from urllib.parse import urlsplit

from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import State
from starlette.exceptions import HTTPException as StarletteHTTPException

from qbot.agent.protocol import ANTHROPIC_PATH, GATEWAY_HOST, OLLAMA_PATH, ModelChoice
from qbot.db import Database
from qbot.deps import Clock, timestamp
from qbot.facts.prompt import facts_prompt
from qbot.gateway import checkpoints, private_reads
from qbot.gateway.anthropic import ANTHROPIC_KEY_SECRET, NO_KEY, AnthropicUpstream, Refused
from qbot.gateway.anthropic import checked_body as checked_model_call
from qbot.gateway.grants import Grant, Grants
from qbot.gateway.tools import ToolContext, ToolRegistry, ToolResult, validation_words
from qbot.gateway.usage import claude_usage, metered, ollama_usage
from qbot.inbox import store as inbox
from qbot.model.catalog import dollars, is_cloud_model
from qbot.model.ollama import Ollama, OllamaUnreachable
from qbot.secret_store import SecretError, SecretStore
from qbot.skills import library as skills

log = logging.getLogger("qbot.gateway")

NOT_LOCAL = "The gateway only answers on this Mac."
WRONG_HOST = f"The gateway only answers as {GATEWAY_HOST}."
NO_BROWSERS = "The gateway doesn't answer browsers."
NO_KEY_GIVEN = "The gateway needs a running Task's key."
NOT_SERVED = "The gateway doesn't serve that."
NOT_ON_CLAUDE = "This Task runs on Ollama, not Claude."
NOT_ON_OLLAMA = "This Task runs on Claude, not Ollama."
MAX_OLLAMA_BODY_BYTES = 8 * 1024 * 1024
# A tool call's id, as Claude, Ollama and the fakes make them ("toolu_01…", a uuid, "c1").
CALL_ID = r"^[A-Za-z0-9_.:-]+$"


def budget_words(budget_usd: float) -> str:
    return (
        f"This Task has spent its {dollars(budget_usd)} budget. Stop and answer with what you have."
    )


def monthly_limit_words(limit_usd: float) -> str:
    return (
        f"qbot has reached its {dollars(limit_usd)} monthly limit for Claude. Stop and answer "
        "with what you have."
    )


NOT_APPROVED = (
    "{tool} only runs once the Owner approves it in the Inbox, and only as approved. "
    "Call it as proposed and wait for the Owner's decision."
)
# A tool that failed inside qbot: nothing it did was saved (its transaction rolled back).
TOOL_FAILED = (
    "{tool} failed inside qbot, so nothing it did was saved. Don't call it again in this Task; "
    "say in your answer that it failed."
)
TOOL_FAILED_LINE = "{tool} failed inside qbot: nothing it did was saved"
MAX_JSON_BYTES = 40 * 1024 * 1024
DEFAULT_GATEWAY_PORT = 3180


def gateway_port(env: Mapping[str, str] | None = None) -> int:
    """QBOT_GATEWAY_PORT (3180): where the service serves the gateway, on 127.0.0.1."""
    value = (os.environ if env is None else env).get("QBOT_GATEWAY_PORT")
    return int(value) if value else DEFAULT_GATEWAY_PORT


MAX_TOOL_CALL_BYTES = 256 * 1024


def is_loopback(address: str) -> bool:
    try:
        return ipaddress.ip_address(address).is_loopback
    except ValueError:
        return False


def _hostname(host_header: str) -> str | None:
    try:
        return urlsplit(f"//{host_header}").hostname
    except ValueError:
        return None


def _refusal(status: int, detail: str) -> JSONResponse:
    return JSONResponse({"detail": detail}, status_code=status)


def _key(request: Request) -> str | None:
    api_key = request.headers.get("x-api-key")
    if api_key:
        return api_key
    auth = request.headers.get("authorization", "")
    scheme, _, token = auth.partition(" ")
    if scheme.lower() == "bearer" and token:
        return token.strip()
    return None


async def _parsed[M: BaseModel](request: Request, model: type[M], limit: int = MAX_JSON_BYTES) -> M:
    raw = await request.body()
    if len(raw) > limit:
        raise Refused(413, "That request is too large.")
    try:
        return model.model_validate_json(raw)
    except ValidationError as error:
        raise Refused(422, validation_words(error)) from None


class _ToolCall(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    name: str
    arguments: dict[str, Any]
    # The model's id for this tool call, as the agent's checkpoint holds it: a resumed Task
    # re-runs a step under the same id (`ToolContext.call_id`).
    call_id: Annotated[str, Field(min_length=1, max_length=200, pattern=CALL_ID)] | None = None


def _cut(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return text[:limit] + f"\n… (cut to {limit} characters)"


class Gateway:
    def __init__(
        self,
        *,
        database: Database,
        secret_store: SecretStore,
        clock: Clock,
        tools: ToolRegistry,
        anthropic: AnthropicUpstream | None = None,
        ollama: Ollama | None = None,
        state: State | None = None,
    ) -> None:
        self.database = database
        # The app's `app.state`, which every tool call's context carries (`ToolContext.state`).
        self.state = state if state is not None else State()
        self.secret_store = secret_store
        self.clock = clock
        self.tools = tools
        self.anthropic = anthropic if anthropic is not None else AnthropicUpstream()
        self.ollama = ollama if ollama is not None else Ollama()
        self.grants = Grants()
        self.app = self._build()

    def open(
        self,
        task_id: str,
        thread_id: str,
        model: ModelChoice,
        *,
        subagent_model: ModelChoice | None = None,
        budget_usd: float | None = None,
        monthly_limit_usd: float | None = None,
        ollama_base: str | None = None,
        read_private: bool = False,
    ) -> Grant:
        """A grant for a Task that is starting: its key goes to the agent on stdin only.
        `subagent_model`: what its Subagents run on, when not `model`. On Claude, the gateway
        refuses model calls once the Task's usage, on either model, reaches `budget_usd`
        (`monthly_limit_usd` set when that is what is left of the month's limit, so the refusal
        names it); on Ollama, it forwards to `ollama_base`. `read_private`: the Task starts as
        having read something private (its Conversation's)."""
        return self.grants.issue(
            task_id,
            thread_id,
            model,
            subagent_model=subagent_model,
            budget_usd=budget_usd,
            monthly_limit_usd=monthly_limit_usd,
            ollama_base=ollama_base,
            read_private=read_private,
        )

    def close(self, grant: Grant) -> None:
        self.grants.revoke(grant)

    def _build(self) -> FastAPI:
        app = FastAPI(title="qbot gateway", openapi_url=None, docs_url=None, redoc_url=None)
        app.middleware("http")(self._guard)

        async def not_served(request: Request, _: Exception) -> Response:
            log.info("refused %s %s: not served", request.method, request.url.path)
            return _refusal(404, NOT_SERVED)

        async def refused(request: Request, error: Exception) -> Response:
            status, detail = (
                (error.status, error.detail) if isinstance(error, Refused) else (500, "")
            )
            log.info("refused %s %s: %s", request.method, request.url.path, detail)
            return _refusal(status, detail)

        app.add_exception_handler(StarletteHTTPException, not_served)
        app.add_exception_handler(Refused, refused)

        app.post(ANTHROPIC_PATH + "/{path:path}")(self._model_call)
        app.post(OLLAMA_PATH + "/api/chat")(self._ollama_chat)
        app.post("/checkpoints/get")(self._checkpoint_get)
        app.post("/checkpoints/list")(self._checkpoint_list)
        app.post("/checkpoints/put")(self._checkpoint_put)
        app.post("/checkpoints/writes")(self._checkpoint_writes)
        app.post("/tools/list")(self._tools_list)
        app.post("/tools/call")(self._tools_call)
        app.post("/skills/list")(self._skills_list)
        app.post("/skills/read")(self._skills_read)
        app.post("/facts")(self._facts)
        return app

    async def _guard(
        self, request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        why: tuple[int, str] | None = None
        client = request.client.host if request.client is not None else ""
        hostname = _hostname(request.headers.get("host", ""))
        if not is_loopback(client):
            why = (403, NOT_LOCAL)
        elif hostname != GATEWAY_HOST:
            why = (403, WRONG_HOST)
        elif "origin" in request.headers or "sec-fetch-site" in request.headers:
            why = (403, NO_BROWSERS)
        else:
            key = _key(request)
            grant = self.grants.find(key) if key else None
            if grant is None:
                why = (401, NO_KEY_GIVEN)
            else:
                request.state.grant = grant
        if why is not None:
            log.info("refused %s %s: %s", request.method, request.url.path, why[1])
            return _refusal(*why)
        return await call_next(request)

    # --- The model call ---

    async def _model_call(self, path: str, request: Request) -> Response:
        grant: Grant = request.state.grant
        if grant.model.provider != "anthropic":
            raise Refused(403, NOT_ON_CLAUDE)
        body = checked_model_call(await request.body(), grant.model_names)
        carried = private_reads.model_tools(body)
        if carried:
            with self.database.read() as db:
                read = private_reads.sources(db, grant)
            if read:
                raise Refused(
                    403, private_reads.MODEL_TOOLS_CLOSED.format(tools=", ".join(carried))
                )
        if grant.budget_usd is not None and grant.budget_spent and "count_tokens" not in path:
            grant.budget_stopped = True
            if grant.monthly_limit_usd is not None:
                raise Refused(402, monthly_limit_words(grant.monthly_limit_usd))
            raise Refused(402, budget_words(grant.budget_usd))
        try:
            api_key = await run_in_threadpool(self.secret_store.read, ANTHROPIC_KEY_SECRET)
        except SecretError:
            api_key = None
        if not api_key:
            raise Refused(503, NO_KEY)
        status, headers, chunks = await self.anthropic.forward(
            "/" + path, request.url.query, dict(request.headers), body, api_key
        )
        if path == "v1/messages" and status < 400:
            model: str = body["model"]
            chunks = metered(chunks, lambda raw: claude_usage(raw, model), grant.usage.add)
        return StreamingResponse(chunks, status_code=status, headers=headers)

    async def _ollama_chat(self, request: Request) -> Response:
        """One chat call to Ollama on this Mac, for the Task's own model: never a cloud model,
        never another address than the one the app gave the grant."""
        grant: Grant = request.state.grant
        if grant.model.provider != "ollama" or grant.ollama_base is None:
            raise Refused(403, NOT_ON_OLLAMA)
        raw = await request.body()
        if len(raw) > MAX_OLLAMA_BODY_BYTES:
            raise Refused(413, "That model call is too large.")
        try:
            body: Any = json.loads(raw)
        except ValueError:
            raise Refused(400, "A model call is one JSON object.") from None
        if not isinstance(body, dict):
            raise Refused(400, "A model call is one JSON object.")
        model: Any = cast(dict[str, Any], body).get("model")
        if model != grant.model.name or is_cloud_model(str(model)):
            raise Refused(403, f"This Task runs on {grant.model.name} only.")
        try:
            status, headers, chunks = await self.ollama.chat(grant.ollama_base, raw)
        except OllamaUnreachable as error:
            raise Refused(502, str(error)) from None
        if status < 400:
            chunks = metered(chunks, ollama_usage, grant.usage.add)
        return StreamingResponse(chunks, status_code=status, headers=headers)

    # --- Checkpoints ---

    async def _checkpoint_get(self, request: Request) -> dict[str, Any]:
        body = await _parsed(request, checkpoints.GetCheckpoint)
        thread = request.state.grant.thread_id
        with self.database.read() as db:
            return {"checkpoint": checkpoints.get(db, thread, body)}

    async def _checkpoint_list(self, request: Request) -> dict[str, Any]:
        body = await _parsed(request, checkpoints.ListCheckpoints)
        thread = request.state.grant.thread_id
        with self.database.read() as db:
            return {"checkpoints": checkpoints.list_(db, thread, body)}

    async def _checkpoint_put(self, request: Request) -> dict[str, Any]:
        body = await _parsed(request, checkpoints.PutCheckpoint)
        async with self.database.transaction() as db:
            checkpoints.put(db, request.state.grant.thread_id, body)
        return {}

    async def _checkpoint_writes(self, request: Request) -> dict[str, Any]:
        body = await _parsed(request, checkpoints.PutWrites)
        async with self.database.transaction() as db:
            checkpoints.put_writes(db, request.state.grant.thread_id, body)
        return {}

    # --- The Owner's Facts: not a private read (ADR-0004), they are the Owner's own words ---

    async def _facts(self, request: Request) -> dict[str, str]:
        await _parsed(request, _Empty, limit=1024)
        with self.database.read() as db:
            return {"prompt": facts_prompt(db)}

    # --- qbot's tools ---

    async def _tools_list(self, request: Request) -> dict[str, Any]:
        await _parsed(request, _Empty, limit=1024)
        async with self.database.transaction() as db:
            private_reads.note_read_before(db, request.state.grant)
            read = private_reads.sources(db, request.state.grant)
            # A run that resumes a pause pauses before the same tools, though one is On since.
            paused = inbox.paused_tools(db, request.state.grant.task_id)
        tools = self.tools.all()
        return {
            "tools": [
                spec | {"approval": True} if spec["name"] in paused else spec
                for spec in (tool.spec() for tool in tools)
            ],
            "closed": private_reads.closed(tools, read),
        }

    async def _tools_call(self, request: Request) -> dict[str, Any]:
        grant: Grant = request.state.grant
        call = await _parsed(request, _ToolCall, limit=MAX_TOOL_CALL_BYTES)
        tool = self.tools.get(call.name)
        if tool is None:
            raise Refused(404, f"qbot has no tool named {call.name[:64]}.")
        if grant.calls[tool.name] >= tool.max_calls_per_task:
            raise Refused(
                429,
                f"{tool.name} has been called its {tool.max_calls_per_task} times for this "
                "Task. Answer with what you have.",
            )
        try:
            arguments = tool.input.model_validate_json(json.dumps(call.arguments))
        except ValidationError as error:
            raise Refused(422, validation_words(error)) from None

        def allowed_and_counted(db: sqlite3.Connection) -> tuple[inbox.Taken | None, Any]:
            """Counts the call, and takes its approval if it needs one. Gives the approval and
            the arguments to run: an approved call runs with what the Owner approved (their text,
            if they edited it), checked by the strict input again. Raising rolls it back."""
            # Taken for an On tool too: one the Owner set On while this approved call waited.
            approval = inbox.take_approval(
                db,
                task_id=grant.task_id,
                thread_id=grant.thread_id,
                tool=tool.name,
                arguments=arguments.model_dump_json(),
                now=timestamp(self.clock()),
            )
            read = private_reads.sources(db, grant)
            if approval is None and private_reads.closes(tool, read):
                to = tool.outbound.name if tool.outbound is not None else tool.name
                line = private_reads.skipped_line(tool.name, to)
                if tool.outbound is not None and tool.outbound.closed_line is not None:
                    line = tool.outbound.closed_line
                if line not in grant.answer_lines:
                    grant.add_answer_line(line)
                raise Refused(403, private_reads.closed_words(tool.name, to))
            run_with: Any = arguments
            if approval is None and tool.proposal is not None:
                raise Refused(403, NOT_APPROVED.format(tool=tool.name))
            if approval is not None and approval.approved.edited:
                try:
                    run_with = tool.input.model_validate_json(approval.arguments)
                except ValidationError as error:
                    raise Refused(422, validation_words(error)) from None
            grant.calls[tool.name] += 1
            return approval, run_with

        def uncounted() -> None:
            # An approved call that failed didn't use its approval up: it may be called again.
            if tool.proposal is not None:
                grant.calls[tool.name] -= 1

        def context(db: sqlite3.Connection, approval: inbox.Taken | None) -> ToolContext:
            return ToolContext(
                task_id=grant.task_id,
                thread_id=grant.thread_id,
                db=db,
                clock=self.clock,
                add_answer_line=grant.add_answer_line,
                database=self.database,
                state=self.state,
                approved=None if approval is None else approval.approved,
                call_id=call.call_id,
            )

        def read_after(db: sqlite3.Connection, result: ToolResult) -> set[str]:
            # Once the call worked: a private read is recorded before its result goes back. One
            # that found nothing of the Owner's handed nothing private to the model.
            if tool.private_read and not result.found_nothing:
                private_reads.record(db, grant, tool)
            return private_reads.sources(db, grant)

        async def run() -> tuple[ToolResult, set[str]]:
            result: ToolResult
            read: set[str]
            if inspect.iscoroutinefunction(tool.run):
                # Never holding the write lock across its awaits (`qbot.gateway.tools`).
                async with self.database.transaction() as db:
                    approval, run_with = allowed_and_counted(db)
                try:
                    with self.database.read() as db:
                        result = await tool.run(context(db, approval), run_with)
                except Exception:
                    uncounted()
                    if approval is not None:
                        async with self.database.transaction() as db:
                            inbox.give_back_approval(db, approval.approved.proposal_id)
                    raise
                async with self.database.transaction() as db:
                    read = read_after(db, result)
            else:

                def run_sync() -> tuple[ToolResult, set[str]]:
                    with self.database.connect() as db:
                        approval, run_with = allowed_and_counted(db)
                        try:
                            outcome = tool.run(context(db, approval), run_with)
                            if isinstance(outcome, Awaitable):
                                raise TypeError(
                                    f"Gateway tool {tool.name} awaits: make it `async def`."
                                )
                            return outcome, read_after(db, outcome)
                        except Exception:
                            uncounted()  # Its approval is given back as the write rolls back.
                            raise

                result, read = await asyncio.to_thread(run_sync)
            return result, read

        try:
            result, read = await run()
        except Refused:
            raise
        except Exception:
            # Never silent: the Owner sees it under the answer, the model is told, the log says
            # why. Its transaction has rolled back.
            log.exception("Task %s: gateway tool %s failed", grant.task_id, tool.name)
            line = TOOL_FAILED_LINE.format(tool=tool.name)
            if line not in grant.answer_lines:
                grant.add_answer_line(line)
            raise Refused(500, TOOL_FAILED.format(tool=tool.name)) from None
        content: list[dict[str, str]] = [
            {"type": "text", "text": _cut(result.text, tool.max_result_chars)}
        ]
        content += [
            {"type": "image", "mime_type": image.mime_type, "base64": image.base64}
            for image in result.images
        ]
        return {
            "content": content,
            "private_read": tool.private_read and not result.found_nothing,
            "closed": private_reads.closed(self.tools.all(), read),
        }

    # --- The Owner's Skills ---

    def _skills_root(self) -> Path:
        # The database is the data dir's qbot.db; the Skills' files are beside it.
        return skills.library_root(self.database.path.parent)

    async def _skills_list(self, request: Request) -> dict[str, Any]:
        await _parsed(request, _Empty, limit=1024)

        def listing() -> list[Any]:
            # In a worker thread: it reads the Skills' folders, and writes (`qbot.db`).
            with self.database.connect() as db:
                return list(skills.for_agent(db, self._skills_root()))

        listed = await asyncio.to_thread(listing)
        return {"skills": [skill.model_dump() for skill in listed]}

    async def _skills_read(self, request: Request) -> dict[str, Any]:
        grant: Grant = request.state.grant
        body = await _parsed(request, _SkillRead, limit=4096)

        def read() -> str:
            # In a worker thread: it reads a Skill's file, and records the read (`qbot.db`).
            with self.database.connect() as db:
                return skills.read_for_agent(
                    db,
                    self._skills_root(),
                    task_id=grant.task_id,
                    name=body.name,
                    path=body.path,
                    now=timestamp(self.clock()),
                )

        try:
            text = await asyncio.to_thread(read)
        except skills.SkillRefused as refused:
            raise Refused(404, str(refused)) from None
        return {"text": text}


class _SkillRead(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    name: Annotated[str, Field(max_length=64)]
    path: Annotated[str, Field(max_length=600)]


class _Empty(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
