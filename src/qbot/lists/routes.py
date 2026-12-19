"""The Notes page's List API (Owner only, behind the session; qbot#10). A List is listed, read and
deleted as a Note (`/api/notes`); here one is made and changed: tick, remove, clear the ticked
ones, move, edit an item in place, or add items typed as in chat (`milk, bub: 1234`)."""

from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from qbot.deps import ClockDep, DbDep, writing
from qbot.lists import store
from qbot.lists.items import (
    AddTyped,
    Clear,
    Edit,
    ListChange,
    ListRefused,
    Move,
    Remove,
    Toggle,
    items_of,
)
from qbot.notes.routes import NoteView, note_view

router = APIRouter(prefix="/lists")


class NewList(BaseModel):
    title: Annotated[str, Field(max_length=200)]


class ToggleItem(BaseModel):
    type: Literal["toggle"]
    itemId: str


class RemoveItem(BaseModel):
    type: Literal["remove"]
    itemId: str


class ClearDone(BaseModel):
    type: Literal["clear"]


class MoveItem(BaseModel):
    type: Literal["move"]
    itemId: str
    to: Annotated[int, Field(ge=0)]


class EditItem(BaseModel):
    type: Literal["edit"]
    itemId: str
    text: Annotated[str | None, Field(max_length=1000)] = None
    key: Annotated[str | None, Field(max_length=1000)] = None
    value: Annotated[str | None, Field(max_length=1000)] = None


class AddItems(BaseModel):
    type: Literal["add"]
    items: Annotated[str, Field(min_length=1, max_length=50_000)]
    """As typed in chat: commas or new lines between items, `key: value` for an entry."""


class ListChangeBody(BaseModel):
    change: Annotated[
        ToggleItem | RemoveItem | ClearDone | MoveItem | EditItem | AddItems,
        Field(discriminator="type"),
    ]


def _change(body: ListChangeBody) -> ListChange:
    match body.change:
        case ToggleItem(itemId=item_id):
            return Toggle(item_id)
        case RemoveItem(itemId=item_id):
            return Remove(item_id)
        case ClearDone():
            return Clear()
        case MoveItem(itemId=item_id, to=to):
            return Move(item_id, to)
        case EditItem(itemId=item_id, text=text, key=key, value=value):
            return Edit(item_id, text=text, key=key, value=value)
        case AddItems(items=typed):
            return AddTyped(tuple(items_of(typed)))


def _refused(refused: ListRefused) -> HTTPException:
    return HTTPException(status_code=refused.status, detail=refused.words)


@router.post("", status_code=201)
def create(body: NewList, db: DbDep, clock: ClockDep) -> NoteView:
    try:
        with writing(db):
            return note_view(store.create(db, clock(), body.title))
    except ListRefused as refused:
        raise _refused(refused) from None


@router.patch("/{list_id}")
def change(list_id: str, body: ListChangeBody, db: DbDep, clock: ClockDep) -> NoteView:
    try:
        with writing(db):
            return note_view(store.change(db, clock(), list_id, _change(body)))
    except ListRefused as refused:
        raise _refused(refused) from None
