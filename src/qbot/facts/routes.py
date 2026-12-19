"""Settings → Facts: list, add, edit, move and delete the Owner's Facts. Every change answers with
the whole list, in order, which the page shows."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from qbot.db import Database
from qbot.deps import ClockDep
from qbot.facts import store
from qbot.facts.store import FACT_MAX_LENGTH, FACTS_MAX, Fact, FactRefused, NoSuchFact

router = APIRouter(prefix="/facts")


class FactView(BaseModel):
    id: str
    text: str


class FactsView(BaseModel):
    facts: list[FactView]
    max: int = FACTS_MAX
    maxLength: int = FACT_MAX_LENGTH
    # The Fact a change added, edited, moved or deleted.
    factId: str | None = None


class FactWords(BaseModel):
    # Generous: the store says why words are too long, in the Owner's words.
    text: Annotated[str, Field(max_length=4 * FACT_MAX_LENGTH)]


class FactPlace(BaseModel):
    to: Annotated[int, Field(ge=0, le=10_000)]


def _database(request: Request) -> Database:
    return request.app.state.database


DatabaseDep = Annotated[Database, Depends(_database)]


def _view(facts: list[Fact], changed: Fact | None = None) -> FactsView:
    return FactsView(
        facts=[FactView(id=f.id, text=f.text) for f in facts],
        factId=None if changed is None else changed.id,
    )


@router.get("", response_model_exclude_none=True)
def facts(database: DatabaseDep) -> FactsView:
    with database.connect() as db:
        return _view(store.listing(db))


# Each change runs on a connection of its own whose first statement writes (`qbot.facts.store`).
@router.post("", status_code=201)
def add(body: FactWords, database: DatabaseDep, clock: ClockDep) -> FactsView:
    try:
        with database.connect() as db:
            fact = store.add(db, clock(), body.text)
            return _view(store.listing(db), fact)
    except FactRefused as refused:
        raise HTTPException(status_code=400, detail=str(refused)) from None


@router.patch("/{fact_id}")
def edit(fact_id: str, body: FactWords, database: DatabaseDep, clock: ClockDep) -> FactsView:
    try:
        with database.connect() as db:
            fact = store.update(db, clock(), fact_id, body.text)
            return _view(store.listing(db), fact)
    except FactRefused as refused:
        raise HTTPException(status_code=400, detail=str(refused)) from None
    except NoSuchFact as missing:
        raise HTTPException(status_code=404, detail=str(missing)) from None


@router.post("/{fact_id}/move")
def move(fact_id: str, body: FactPlace, database: DatabaseDep) -> FactsView:
    try:
        with database.connect() as db:
            fact = store.move(db, fact_id, body.to)
            return _view(store.listing(db), fact)
    except NoSuchFact as missing:
        raise HTTPException(status_code=404, detail=str(missing)) from None


@router.delete("/{fact_id}")
def delete(fact_id: str, database: DatabaseDep) -> FactsView:
    try:
        with database.connect() as db:
            fact = store.remove(db, fact_id)
            return _view(store.listing(db), fact)
    except NoSuchFact as missing:
        raise HTTPException(status_code=404, detail=str(missing)) from None
