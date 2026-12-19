"""The To-dos page's API: list, add, Done, Snooze and Delete."""

from typing import Annotated

from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel, Field

from qbot.deps import ClockDep, DbDep, writing
from qbot.todos import store
from qbot.todos.store import Change, NoSuchTodo, TodoList, TodoRefused, TodoView

router = APIRouter(prefix="/todos")


class NewTodo(BaseModel):
    # Longer than a to-do may be, so the Owner hears why it's refused.
    text: Annotated[str, Field(max_length=2000)]
    due: Annotated[str | None, Field(max_length=40)] = None


@router.get("")
def list_todos(db: DbDep, clock: ClockDep) -> TodoList:
    return store.listing(db, clock())


@router.post("", status_code=201)
def add_todo(body: NewTodo, db: DbDep, clock: ClockDep) -> TodoView:
    try:
        with writing(db):
            return store.add(db, clock(), body.text, body.due, "web")
    except TodoRefused as refused:
        raise HTTPException(status_code=400, detail=str(refused)) from None


@router.post("/{todo_id}/{change}")
def change_todo(todo_id: str, change: Change, db: DbDep, clock: ClockDep) -> TodoView:
    try:
        with writing(db):
            return store.change(db, clock(), todo_id, change)
    except NoSuchTodo:
        raise HTTPException(status_code=404, detail=store.NO_SUCH_TODO) from None
    except TodoRefused as refused:
        raise HTTPException(status_code=400, detail=str(refused)) from None


@router.delete("/{todo_id}", status_code=204)
def delete_todo(todo_id: str, db: DbDep, clock: ClockDep) -> Response:
    try:
        with writing(db):
            store.delete(db, clock(), todo_id)
    except NoSuchTodo:
        raise HTTPException(status_code=404, detail=store.NO_SUCH_TODO) from None
    return Response(status_code=204)
