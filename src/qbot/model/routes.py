"""Settings → Model's API: what the next Task runs on, the Anthropic API key, and the checks.

- `GET /api/model`, `PUT /api/model`: Claude (routine model, model for harder requests, per-Task
  budget, monthly limit, and what this month has cost so far) or Ollama (address, model).
- `PUT /api/model/key`, `DELETE /api/model/key`: the API key, into the Keychain as
  `anthropic-api-key` (listed in Settings → Secrets by name); never sent back.
- `POST /api/model/check`: one minimal request to Claude with a pasted key, or the saved one.
- `POST /api/model/ollama-check`: Ollama's models on this Mac, and a tiny prompt to the picked one.

Saving never checks, and checking never saves (but a check of the saved key is remembered).
"""

import sqlite3
from dataclasses import replace
from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool

from qbot.db import Database
from qbot.deps import ClockDep, DbDep, SecretStoreDep, get_database, timestamp
from qbot.gateway.anthropic import ANTHROPIC_KEY_SECRET, AnthropicUpstream
from qbot.model import monthly
from qbot.model import settings as stored
from qbot.model.catalog import (
    ADDRESS_PROBLEM,
    BUDGET_DEFAULT_USD,
    BUDGET_MAX_USD,
    BUDGET_MIN_USD,
    CHECK_MODEL,
    CLAUDE_MODELS,
    budget_problem,
    claude_model_problem,
    ollama_base,
    ollama_model_problem,
)
from qbot.model.ollama import Ollama, OllamaUnreachable
from qbot.secret_store import SecretError, secret_value_problem
from qbot.time_zone import owner_zone

router = APIRouter(prefix="/model")

NO_KEY = "Paste an Anthropic API key first."
NO_LOCAL_MODEL = "Pick a local model first: Check Ollama lists the ones it has."


def get_anthropic(request: Request) -> AnthropicUpstream:
    return request.app.state.gateway.anthropic


def get_ollama(request: Request) -> Ollama:
    return request.app.state.ollama


AnthropicDep = Annotated[AnthropicUpstream, Depends(get_anthropic)]
DatabaseDep = Annotated[Database, Depends(get_database)]
OllamaDep = Annotated[Ollama, Depends(get_ollama)]


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ClaudeModelView(BaseModel):
    id: str
    label: str
    note: str


class KeyCheckView(BaseModel):
    works: bool
    at: str


class BudgetBounds(BaseModel):
    min: float
    max: float
    default: float


class ModelView(BaseModel):
    provider: Literal["anthropic", "ollama"]
    routineModel: str
    harderModel: str
    taskBudgetUsd: float
    monthlyLimitUsd: float
    # What the Tasks started this month cost, from the 1st in the Owner's time zone.
    monthSpentUsd: float
    ollamaUrl: str
    ollamaModel: str | None
    keySaved: bool
    keyCheck: KeyCheckView | None
    claudeModels: list[ClaudeModelView]
    budgetBounds: BudgetBounds
    monthlyLimitBounds: BudgetBounds


class SaveModel(_Body):
    provider: Literal["anthropic", "ollama"]
    routineModel: Annotated[str, Field(max_length=100)] | None = None
    harderModel: Annotated[str, Field(max_length=100)] | None = None
    taskBudgetUsd: float | None = None
    monthlyLimitUsd: float | None = None
    ollamaUrl: Annotated[str, Field(max_length=300)] | None = None
    ollamaModel: Annotated[str, Field(max_length=300)] | None = None


class PastedKey(_Body):
    apiKey: Annotated[str, Field(max_length=10_000)] = ""


class KeyCheckAnswer(BaseModel):
    works: bool
    message: str


class OllamaCheckRequest(_Body):
    ollamaUrl: Annotated[str, Field(max_length=300)]
    ollamaModel: Annotated[str, Field(max_length=300)] | None = None


class OllamaCheckAnswer(BaseModel):
    ok: bool
    models: list[str]
    message: str


def _key_saved(db: sqlite3.Connection) -> bool:
    return (
        db.execute("SELECT 1 FROM secrets WHERE name = ?", (ANTHROPIC_KEY_SECRET,)).fetchone()
        is not None
    )


def _view(db: sqlite3.Connection, now: datetime) -> ModelView:
    current = stored.load(db)
    check = current.key_check
    return ModelView(
        provider=current.provider,
        routineModel=current.routine_model,
        harderModel=current.harder_model,
        taskBudgetUsd=current.task_budget_usd,
        monthlyLimitUsd=current.monthly_limit_usd,
        monthSpentUsd=round(monthly.spent_usd(db, now, owner_zone()), 6),
        ollamaUrl=current.ollama_url,
        ollamaModel=current.ollama_model,
        keySaved=_key_saved(db),
        keyCheck=None if check is None else KeyCheckView(works=check.works, at=check.at),
        claudeModels=[ClaudeModelView(id=m.id, label=m.label, note=m.note) for m in CLAUDE_MODELS],
        budgetBounds=BudgetBounds(
            min=BUDGET_MIN_USD, max=BUDGET_MAX_USD, default=BUDGET_DEFAULT_USD
        ),
        monthlyLimitBounds=BudgetBounds(
            min=monthly.LIMIT_MIN_USD, max=monthly.LIMIT_MAX_USD, default=monthly.LIMIT_DEFAULT_USD
        ),
    )


def _refuse(words: str | None) -> None:
    if words is not None:
        raise HTTPException(status_code=400, detail=words)


def _base(url: str) -> str:
    base = ollama_base(url)
    if base is None:
        raise HTTPException(status_code=400, detail=ADDRESS_PROBLEM)
    return base


def _api_key_problem(value: str) -> str | None:
    """Why `value` can't be saved or checked as an Anthropic API key. Never repeats it."""
    if value == "":
        return NO_KEY
    if value.startswith("sk-ant-oat"):
        return (
            "That's a Claude subscription token, not an Anthropic API key. Make an API key in "
            "the Claude Console."
        )
    if not value.startswith("sk-ant-"):
        return (
            "That isn't an Anthropic API key (they start sk-ant-). Make one in the Claude Console."
        )
    return secret_value_problem(value)


@router.get("")
def current_model(db: DbDep, clock: ClockDep) -> ModelView:
    return _view(db, clock())


@router.put("")
def save_model(body: SaveModel, database: DatabaseDep, clock: ClockDep) -> ModelView:
    # It reads, then writes: its transaction holds the write lock from the start, so a Task
    # writing meanwhile can't make it fail ("database is locked").
    with database.connect() as db:
        return _saved(db, body, clock())


def _saved(db: sqlite3.Connection, body: SaveModel, now: datetime) -> ModelView:
    current = stored.load(db)
    if body.provider == "anthropic":
        routine = body.routineModel if body.routineModel is not None else current.routine_model
        harder = body.harderModel if body.harderModel is not None else current.harder_model
        _refuse(claude_model_problem(routine))
        _refuse(claude_model_problem(harder))
        cents = current.task_budget_cents
        if body.taskBudgetUsd is not None:
            _refuse(budget_problem(body.taskBudgetUsd))
            cents = round(body.taskBudgetUsd * 100)
        limit_cents = current.monthly_limit_cents
        if body.monthlyLimitUsd is not None:
            _refuse(monthly.limit_problem(body.monthlyLimitUsd))
            limit_cents = round(body.monthlyLimitUsd * 100)
        updated = replace(
            current,
            provider="anthropic",
            routine_model=routine,
            harder_model=harder,
            task_budget_cents=cents,
            monthly_limit_cents=limit_cents,
        )
    else:
        base = _base(body.ollamaUrl if body.ollamaUrl is not None else current.ollama_url)
        model = (body.ollamaModel or "").strip()
        if model == "":
            raise HTTPException(status_code=400, detail=NO_LOCAL_MODEL)
        _refuse(ollama_model_problem(model))
        updated = replace(current, provider="ollama", ollama_url=base, ollama_model=model)
    stored.save(db, updated)
    return _view(db, now)


# These routes wait on the Keychain or the network, so they open their transaction only after
# that wait, and off the event loop (Tasks write on it), holding the write lock only for their
# few statements.


def _listed_key(database: Database, saved_at: str | None, now: datetime) -> ModelView:
    """Lists the API key in Settings → Secrets (`saved_at`), or takes it off (None)."""
    with database.connect() as db:
        if saved_at is None:
            db.execute("DELETE FROM secrets WHERE name = ?", (ANTHROPIC_KEY_SECRET,))
        else:
            db.execute(
                "INSERT INTO secrets (name, updated_at) VALUES (?, ?) "
                "ON CONFLICT (name) DO UPDATE SET updated_at = excluded.updated_at",
                (ANTHROPIC_KEY_SECRET, saved_at),
            )
        stored.with_key_check(db, None)
        return _view(db, now)


def _remember_check(database: Database, check: stored.KeyCheck) -> None:
    with database.connect() as db:
        stored.with_key_check(db, check)


@router.put("/key")
async def save_key(
    body: PastedKey, database: DatabaseDep, clock: ClockDep, store: SecretStoreDep
) -> ModelView:
    value = body.apiKey.strip()
    _refuse(_api_key_problem(value))
    try:
        await run_in_threadpool(store.write, ANTHROPIC_KEY_SECRET, value)
    except SecretError as error:
        raise HTTPException(status_code=502, detail=str(error)) from error
    now = clock()
    return await run_in_threadpool(_listed_key, database, timestamp(now), now)


@router.delete("/key")
async def remove_key(database: DatabaseDep, clock: ClockDep, store: SecretStoreDep) -> ModelView:
    try:
        await run_in_threadpool(store.delete, ANTHROPIC_KEY_SECRET)
    except SecretError as error:
        raise HTTPException(status_code=502, detail=str(error)) from error
    return await run_in_threadpool(_listed_key, database, None, clock())


@router.post("/check")
async def check_key(
    body: PastedKey,
    database: DatabaseDep,
    clock: ClockDep,
    store: SecretStoreDep,
    anthropic: AnthropicDep,
) -> KeyCheckAnswer:
    pasted = body.apiKey.strip()
    if pasted:
        _refuse(_api_key_problem(pasted))
        key = pasted
    else:
        try:
            key = await run_in_threadpool(store.read, ANTHROPIC_KEY_SECRET) or ""
        except SecretError as error:
            raise HTTPException(status_code=502, detail=str(error)) from error
        if key == "":
            raise HTTPException(status_code=400, detail=NO_KEY)
    result = await anthropic.check_key(key, CHECK_MODEL)
    if not pasted:
        check = stored.KeyCheck(works=result.works, at=timestamp(clock()))
        await run_in_threadpool(_remember_check, database, check)
    return KeyCheckAnswer(works=result.works, message=result.message)


@router.post("/ollama-check")
async def check_ollama(body: OllamaCheckRequest, ollama: OllamaDep) -> OllamaCheckAnswer:
    base = _base(body.ollamaUrl)
    model = (body.ollamaModel or "").strip() or None
    if model is not None:
        _refuse(ollama_model_problem(model))
    try:
        result = await ollama.check(base, model)
    except OllamaUnreachable as error:
        raise HTTPException(status_code=502, detail=str(error)) from None
    return OllamaCheckAnswer(ok=True, models=result.models, message=result.message)
