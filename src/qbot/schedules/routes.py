"""The Schedules page's API: list, make (active at once), edit, pause, resume, delete, approve or
reject one asked for in chat, and delete a tracked value. Every field is checked by
`qbot.schedules.rules`; a refusal is a 400 in the Owner's words."""

from collections.abc import Generator
from contextlib import contextmanager
from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field

from qbot.deps import ClockDep, DbDep
from qbot.schedules import service
from qbot.schedules.rules import ScheduleError, check_rule, check_skip_check
from qbot.schedules.service import NoSuchSchedule, ScheduleView
from qbot.time_zone import owner_time_zone

router = APIRouter(prefix="/schedules")


class ScheduleList(BaseModel):
    timeZone: str
    schedules: list[ScheduleView]


class ScheduleFields(BaseModel):
    """What the form sends. The rule and skip check are checked by hand, for the Owner's words."""

    model_config = ConfigDict(extra="forbid", populate_by_name=True)
    text: Annotated[str, Field(max_length=20_000)]
    rule: dict[str, Any]
    skipIf: dict[str, Any] | None = None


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


@router.get("")
def schedules(db: DbDep) -> ScheduleList:
    return ScheduleList(timeZone=owner_time_zone(), schedules=service.views(db))


@router.post("", status_code=201)
def make(body: ScheduleFields, db: DbDep, clock: ClockDep) -> ScheduleView:
    with _refusals():
        made = service.create(
            db,
            clock(),
            owner_time_zone(),
            text=service.check_text(body.text),
            rule=check_rule(body.rule),
            skip_if=check_skip_check(body.skipIf),
            made_in="page",
        )
        return service.view(db, made)


@router.put("/{number}")
def edit(number: int, body: ScheduleFields, db: DbDep, clock: ClockDep) -> ScheduleView:
    with _refusals():
        service.get(db, number)
        edited = service.edit(
            db,
            clock(),
            number,
            text=service.check_text(body.text),
            rule=check_rule(body.rule),
            skip_if=check_skip_check(body.skipIf),
        )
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
