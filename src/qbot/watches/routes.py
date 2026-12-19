"""The Watches page's API: list them, pause, resume or delete one. A watch is made only from
the Owner's chat words (`chat_commands.py`) and approved in the Inbox."""

from collections.abc import Generator
from contextlib import contextmanager

from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel

from qbot.deps import ClockDep, DbDep
from qbot.watches import service
from qbot.watches.rules import WatchRefused
from qbot.watches.service import NoSuchWatch, WatchView

router = APIRouter(prefix="/watches")


class WatchList(BaseModel):
    watches: list[WatchView]


@contextmanager
def _refusals() -> Generator[None]:
    try:
        yield
    except NoSuchWatch as missing:
        raise HTTPException(status_code=404, detail=str(missing)) from None
    except WatchRefused as refused:
        raise HTTPException(status_code=409, detail=str(refused)) from None


@router.get("")
def watches(db: DbDep) -> WatchList:
    return WatchList(watches=service.views(db))


@router.post("/{number}/pause")
def pause(number: int, db: DbDep) -> WatchView:
    with _refusals():
        return service.view(db, service.pause(db, number))


@router.post("/{number}/resume")
def resume(number: int, db: DbDep, clock: ClockDep) -> WatchView:
    with _refusals():
        return service.view(db, service.resume(db, clock(), number))


@router.delete("/{number}", status_code=204)
def delete(number: int, db: DbDep, clock: ClockDep) -> Response:
    with _refusals():
        service.delete(db, clock(), number)
    return Response(status_code=204)
