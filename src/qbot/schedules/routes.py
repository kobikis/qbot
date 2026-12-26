"""The Schedules page's API: list, make (active at once), edit, pause, resume, delete, approve or
reject one asked for in chat, and delete a tracked value. Every field is checked by
`qbot.schedules.rules`; a refusal is a 400 in the Owner's words.

Where runs answer (qbot#43) is one word, `answersOn`: the web only, or Slack or Telegram once
the Owner has set it up there. The app works out the place itself (the Owner's Slack DM or
Telegram chat); the page never sends one. Making one without the word answers on the Owner's one
Surface, if exactly one is set up; editing one without it, or with the word it has, keeps where
it answers (one asked for in a Slack channel's thread keeps that thread).

Which Claude model runs use is `model`: one of Claude's, or null for the routine model. Editing one
without the field keeps its model."""

import sqlite3
from collections.abc import Generator
from contextlib import contextmanager
from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from qbot.deps import ClockDep, DbDep
from qbot.model import settings as model_settings
from qbot.model.catalog import CLAUDE_MODELS, claude_label
from qbot.schedules import service
from qbot.schedules.rules import ScheduleError, check_rule, check_skip_check
from qbot.schedules.service import AnswersOn, NoSuchSchedule, Schedule, ScheduleView
from qbot.slack.service import SlackService
from qbot.surfaces.owners import Surface
from qbot.telegram.service import TelegramService
from qbot.time_zone import owner_time_zone

router = APIRouter(prefix="/schedules")


class ModelOption(BaseModel):
    id: str
    label: str


class ScheduleList(BaseModel):
    timeZone: str
    schedules: list[ScheduleView]
    surfaces: list[Surface]
    """Where else a run may answer now: the Surfaces set up for the Owner."""
    defaultAnswersOn: AnswersOn
    routineModel: str
    """The routine model's name, which a Schedule with no model of its own runs on."""
    models: list[ModelOption]
    """The models one may be given; none while qbot runs on Ollama, which has one model."""


class ScheduleFields(BaseModel):
    """What the form sends. The rule and skip check are checked by hand, for the Owner's words."""

    model_config = ConfigDict(extra="forbid", populate_by_name=True)
    text: Annotated[str, Field(max_length=20_000)]
    rule: dict[str, Any]
    skipIf: dict[str, Any] | None = None
    answersOn: AnswersOn | None = None
    model: Annotated[str | None, Field(max_length=100)] = None


class TrackedName(BaseModel):
    name: Annotated[str, Field(max_length=200)]


@contextmanager
def _refusals() -> Generator[None]:
    try:
        yield
    except NoSuchSchedule as missing:
        raise HTTPException(status_code=404, detail=str(missing)) from None
    except ScheduleError as refused:
        raise HTTPException(status_code=400, detail=str(refused)) from None


NOT_SET_UP: dict[Surface, str] = {
    "slack": "Slack isn't set up for you yet: connect it and claim it in Settings → Slack.",
    "telegram": "Telegram isn't set up for you yet: connect it and pair in Settings → Telegram.",
}


def _owner_threads(request: Request, db: sqlite3.Connection) -> dict[Surface, str]:
    """Where a run answers on each Surface set up for the Owner (`schedules.thread`)."""
    slack: SlackService = request.app.state.slack
    telegram: TelegramService = request.app.state.telegram
    found: dict[Surface, str | None] = {
        "slack": slack.owner_thread(db),
        "telegram": telegram.owner_thread(),
    }
    return {surface: thread for surface, thread in found.items() if thread is not None}


def _default(threads: dict[Surface, str]) -> AnswersOn:
    """A new Schedule answers on the Owner's one Surface; with none, or both, on the web."""
    return next(iter(threads)) if len(threads) == 1 else "web"


def _thread(answers_on: AnswersOn, threads: dict[Surface, str]) -> str | None:
    if answers_on == "web":
        return None
    thread = threads.get(answers_on)
    if thread is None:
        raise ScheduleError(NOT_SET_UP[answers_on])
    return thread


@router.get("")
def schedules(request: Request, db: DbDep) -> ScheduleList:
    threads = _owner_threads(request, db)
    current = model_settings.load(db)
    offered = CLAUDE_MODELS if current.provider == "anthropic" else ()
    return ScheduleList(
        timeZone=owner_time_zone(),
        schedules=service.views(db),
        surfaces=list(threads),
        defaultAnswersOn=_default(threads),
        routineModel=claude_label(current.routine_model),
        models=[ModelOption(id=model.id, label=model.label) for model in offered],
    )


@router.post("", status_code=201)
def make(body: ScheduleFields, request: Request, db: DbDep, clock: ClockDep) -> ScheduleView:
    with _refusals():
        threads = _owner_threads(request, db)
        made = service.create(
            db,
            clock(),
            owner_time_zone(),
            text=service.check_text(body.text),
            rule=check_rule(body.rule),
            skip_if=check_skip_check(body.skipIf),
            made_in="page",
            thread=_thread(body.answersOn or _default(threads), threads),
            model=body.model,
        )
        return service.view(db, made)


@router.put("/{number}")
def edit(
    number: int, body: ScheduleFields, request: Request, db: DbDep, clock: ClockDep
) -> ScheduleView:
    with _refusals():
        schedule: Schedule = service.get(db, number)
        answers_on = body.answersOn or service.answers_on(schedule)
        moved = answers_on != service.answers_on(schedule)
        # Checked before anything changes, so a refusal leaves the schedule as it was.
        thread = _thread(answers_on, _owner_threads(request, db)) if moved else None
        text = service.check_text(body.text)
        rule, skip_if = check_rule(body.rule), check_skip_check(body.skipIf)
        model = service.check_model(body.model) if "model" in body.model_fields_set else None
        now = clock()
        edited = service.edit(db, now, number, text=text, rule=rule, skip_if=skip_if)
        if moved:
            edited = service.answer_at(db, now, number, thread)
        if "model" in body.model_fields_set:
            edited = service.run_on(db, number, model)
        return service.view(db, edited)


@router.post("/{number}/pause")
def pause(number: int, db: DbDep) -> ScheduleView:
    with _refusals():
        return service.view(db, service.pause(db, number))


@router.post("/{number}/resume")
def resume(number: int, db: DbDep, clock: ClockDep) -> ScheduleView:
    with _refusals():
        return service.view(db, service.resume(db, clock(), number))


@router.post("/{number}/approve")
def approve(number: int, db: DbDep, clock: ClockDep) -> ScheduleView:
    with _refusals():
        return service.view(db, service.approve(db, clock(), number))


@router.post("/{number}/reject", status_code=204)
def reject(number: int, db: DbDep) -> Response:
    with _refusals():
        service.reject(db, number)
    return Response(status_code=204)


@router.delete("/{number}", status_code=204)
def delete(number: int, db: DbDep) -> Response:
    with _refusals():
        service.delete(db, number)
    return Response(status_code=204)


@router.post("/{number}/tracked/delete")
def delete_tracked(number: int, body: TrackedName, db: DbDep) -> ScheduleView:
    with _refusals():
        return service.view(db, service.delete_tracked(db, number, body.name))
