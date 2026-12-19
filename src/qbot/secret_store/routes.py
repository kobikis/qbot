"""Settings → Secrets: list the saved names, paste a value, delete one. No value is sent back."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel

from qbot.db import Database
from qbot.deps import ClockDep, DbDep, SecretStoreDep, get_database, timestamp
from qbot.secret_store import SecretError, secret_name_problem, secret_value_problem

router = APIRouter(prefix="/secrets")

# Writes go through a short transaction of their own, committed before the route returns, not
# DbDep's: that one commits in the dependency's teardown, after a hop through the event loop, and
# a Task writing on the loop meanwhile would wait on its lock while it waits on the loop, until
# both fail with "database is locked".
DatabaseDep = Annotated[Database, Depends(get_database)]


class SecretInfo(BaseModel):
    name: str
    updatedAt: str


class SecretValue(BaseModel):
    value: str


def _checked_name(name: str) -> str:
    problem = secret_name_problem(name)
    if problem is not None:
        raise HTTPException(status_code=400, detail=problem)
    return name


@router.get("")
def list_secrets(db: DbDep) -> list[SecretInfo]:
    rows = db.execute("SELECT name, updated_at FROM secrets ORDER BY name").fetchall()
    return [SecretInfo(name=row["name"], updatedAt=row["updated_at"]) for row in rows]


@router.put("/{name}")
def save_secret(
    name: str, body: SecretValue, database: DatabaseDep, clock: ClockDep, store: SecretStoreDep
) -> SecretInfo:
    _checked_name(name)
    problem = secret_value_problem(body.value)
    if problem is not None:
        raise HTTPException(status_code=400, detail=problem)
    try:
        store.write(name, body.value)
    except SecretError as error:
        raise HTTPException(status_code=502, detail=str(error)) from error
    updated_at = timestamp(clock())
    with database.write() as db:
        db.execute(
            "INSERT INTO secrets (name, updated_at) VALUES (?, ?) "
            "ON CONFLICT (name) DO UPDATE SET updated_at = excluded.updated_at",
            (name, updated_at),
        )
    return SecretInfo(name=name, updatedAt=updated_at)


@router.delete("/{name}", status_code=204)
def delete_secret(name: str, database: DatabaseDep, store: SecretStoreDep) -> Response:
    _checked_name(name)
    try:
        store.delete(name)
    except SecretError as error:
        raise HTTPException(status_code=502, detail=str(error)) from error
    with database.write() as db:
        db.execute("DELETE FROM secrets WHERE name = ?", (name,))
    return Response(status_code=204)
