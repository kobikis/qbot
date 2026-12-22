"""Settings → Memory: what qbot remembers of its past Tasks, newest first, with search; forget one
entry, or everything (the Reply examples too), and pause memory."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request, Response
from pydantic import BaseModel

from qbot.db import Database
from qbot.deps import ClockDep
from qbot.memory import store
from qbot.memory.store import PAGE_LIMIT, PAGE_SIZE, Entry, NotRemembered
from qbot.replies import examples

router = APIRouter(prefix="/memory")


class EntryView(BaseModel):
    id: str
    taskId: str
    at: str
    request: str
    content: str
    failed: bool
    external: bool
    private: bool
    attachments: list[str]
    # Where it came from, in words, and the chat it was asked in.
    source: str
    chat: str | None


class MemoryView(BaseModel):
    entries: list[EntryView]
    total: int
    paused: bool


class Paused(BaseModel):
    paused: bool


class Forgotten(BaseModel):
    forgotten: int


class ForgottenEverything(BaseModel):
    # Memory's entries, and the Reply examples kept with them (qbot#61).
    forgotten: int
    replyExamples: int


def _database(request: Request) -> Database:
    return request.app.state.database


DatabaseDep = Annotated[Database, Depends(_database)]


def _view(entry: Entry) -> EntryView:
    source = "From a chat" if entry.schedule is None else f"From schedule #{entry.schedule}"
    return EntryView(
        id=entry.task_id,
        taskId=entry.task_id,
        at=entry.at,
        request=entry.request,
        content=entry.content,
        failed=entry.failed,
        external=entry.external,
        private=entry.private,
        attachments=list(entry.attachments),
        source=source,
        chat=entry.conversation_id,
    )


@router.get("")
def memory(
    database: DatabaseDep,
    search: Annotated[str, Query(max_length=200)] = "",
    limit: Annotated[int, Query(ge=1, le=PAGE_LIMIT)] = PAGE_SIZE,
) -> MemoryView:
    with database.connect() as db:
        page = store.page(db, search, limit)
    return MemoryView(
        entries=[_view(e) for e in page.entries], total=page.total, paused=page.paused
    )


@router.delete("/{entry_id}", status_code=204)
def forget(entry_id: Annotated[str, Path(max_length=64)], database: DatabaseDep) -> Response:
    try:
        with database.connect() as db:
            store.forget(db, entry_id)
    except NotRemembered as missing:
        raise HTTPException(status_code=404, detail=str(missing)) from None
    return Response(status_code=204)


@router.delete("")
def forget_everything(database: DatabaseDep) -> ForgottenEverything:
    """Every entry, and every Reply example, in one transaction."""
    with database.connect() as db:
        return ForgottenEverything(
            forgotten=store.forget_all(db), replyExamples=examples.forget_all(db)
        )


@router.put("/paused")
def pause(body: Paused, database: DatabaseDep, clock: ClockDep) -> Paused:
    with database.connect() as db:
        store.set_paused(db, clock(), body.paused)
        return Paused(paused=store.paused(db))
