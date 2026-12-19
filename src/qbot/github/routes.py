"""Settings → GitHub's API, ported from software-factory's GitHub for the Assistant card:

- `GET /api/github`: the card: not connected, connected or needing attention, and what the token's
  check found (words, never the token).
- `POST /api/github/check {token}`: asks GitHub whose the token is and what it reaches, by reading
  only; keeps nothing.
- `POST /api/github {token}`: checks it again and keeps it in the Keychain (`github-token`), where
  only the gateway's GitHub tools read it. `DELETE /api/github` deletes both tokens.
- `POST /api/github/notifications {token}`, `DELETE /api/github/notifications`: the optional
  classic token with only the `notifications` scope (`github-notifications-token`).

A refused token is a 422 whose `detail` says why. Changes go one at a time. Each waits on GitHub
or the Keychain first, then writes in a short transaction in a worker thread (`qbot.db`).
"""

import sqlite3
from collections.abc import Callable
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool

from qbot.db import Database
from qbot.deps import ClockDep, DbDep, SecretStoreDep, get_database
from qbot.github import connection
from qbot.github.connection import NOTIFICATIONS_SECRET, TOKEN_SECRET
from qbot.github.service import GitHub
from qbot.github.token_check import (
    Grant,
    NotificationsRefused,
    check_notifications_token,
    check_token,
)
from qbot.github.words import TOKEN_WORDS, notifications_token_words
from qbot.secret_store import SecretError, SecretStore, secret_value_problem

router = APIRouter(prefix="/github")


def get_github(request: Request) -> GitHub:
    return request.app.state.github


GitHubDep = Annotated[GitHub, Depends(get_github)]
DatabaseDep = Annotated[Database, Depends(get_database)]


class PastedToken(BaseModel):
    model_config = ConfigDict(extra="forbid")
    token: Annotated[str, Field(max_length=10_000)] = ""


class RowView(BaseModel):
    label: str
    value: str


class GitHubView(BaseModel):
    state: str
    problem: str | None
    rows: list[RowView]
    notifications: bool


class CheckView(BaseModel):
    login: str
    rows: list[RowView]


class ChangeView(BaseModel):
    message: str
    github: GitHubView


def _view(db: sqlite3.Connection) -> GitHubView:
    card = connection.card(db)
    return GitHubView(
        state=card.state,
        problem=card.problem,
        rows=[RowView(label=r.label, value=r.value) for r in card.rows],
        notifications=card.notifications,
    )


def _pasted(body: PastedToken, empty: str) -> str:
    token = body.token.strip()
    if token == "":
        raise HTTPException(status_code=400, detail=empty)
    return token


async def _checked(github: GitHub, token: str) -> Grant:
    if secret_value_problem(token) is not None:
        raise HTTPException(status_code=422, detail=TOKEN_WORDS["not-a-token"])
    checked = await check_token(github.api, token)
    if not isinstance(checked, Grant):
        raise HTTPException(status_code=422, detail=TOKEN_WORDS[checked.problem])
    return checked


async def _keychain(call: Callable[[], None]) -> None:
    try:
        await run_in_threadpool(call)
    except SecretError as error:
        raise HTTPException(status_code=502, detail=str(error)) from error


async def _change(
    database: Database, change: Callable[[sqlite3.Connection], None], message: str
) -> ChangeView:
    def write() -> GitHubView:
        with database.connect() as db:
            change(db)
            return _view(db)

    return ChangeView(message=message, github=await run_in_threadpool(write))


@router.get("")
def github_card(db: DbDep) -> GitHubView:
    return _view(db)


@router.post("/check")
async def check(body: PastedToken, github: GitHubDep) -> CheckView:
    grant = await _checked(github, _pasted(body, "Paste the token first."))
    rows = connection.grant_rows(grant)
    return CheckView(login=grant.login, rows=[RowView(label=r.label, value=r.value) for r in rows])


@router.post("")
async def connect(
    body: PastedToken,
    github: GitHubDep,
    database: DatabaseDep,
    store: SecretStoreDep,
    clock: ClockDep,
) -> ChangeView:
    token = _pasted(body, "Paste the token first.")
    async with github.changing:
        grant = await _checked(github, token)
        await _keychain(lambda: store.write(TOKEN_SECRET, token))
        now = clock()
        return await _change(
            database,
            lambda db: connection.connect(db, grant, now),
            f"Connected as @{grant.login}. qbot searches and reads your GitHub issues and pull "
            "requests.",
        )


def _delete(store: SecretStore, *names: str) -> Callable[[], None]:
    def delete() -> None:
        for name in names:
            store.delete(name)

    return delete


@router.delete("")
async def disconnect(github: GitHubDep, database: DatabaseDep, store: SecretStoreDep) -> ChangeView:
    async with github.changing:
        await _keychain(_delete(store, TOKEN_SECRET, NOTIFICATIONS_SECRET))
        return await _change(
            database,
            connection.disconnect,
            "Disconnected. qbot's GitHub token is deleted; revoke it on GitHub too if you won't "
            "use it again.",
        )


def _connected_login(database: Database) -> str | None:
    with database.connect() as db:
        return connection.connected_login(db)


@router.post("/notifications")
async def connect_notifications(
    body: PastedToken,
    github: GitHubDep,
    database: DatabaseDep,
    store: SecretStoreDep,
    clock: ClockDep,
) -> ChangeView:
    async with github.changing:
        expected = await run_in_threadpool(_connected_login, database)
        if expected is None:
            raise HTTPException(
                status_code=409, detail="Connect GitHub first, then add its notifications token."
            )
        token = _pasted(body, "Paste the notifications token first.")
        if secret_value_problem(token) is not None:
            raise HTTPException(status_code=422, detail=notifications_token_words("not-a-token"))
        checked = await check_notifications_token(github.api, token)
        if isinstance(checked, NotificationsRefused):
            words = notifications_token_words(checked.problem, checked.scopes)
            raise HTTPException(status_code=422, detail=words)
        if checked.lower() != expected.lower():
            words = notifications_token_words("other-account", login=checked, expected=expected)
            raise HTTPException(status_code=422, detail=words)
        await _keychain(lambda: store.write(NOTIFICATIONS_SECRET, token))
        now = clock()
        return await _change(
            database,
            lambda db: connection.set_notifications(db, now),
            "Notifications connected. qbot lists your review requests and mentions when you ask.",
        )


@router.delete("/notifications")
async def disconnect_notifications(
    github: GitHubDep, database: DatabaseDep, store: SecretStoreDep
) -> ChangeView:
    async with github.changing:
        await _keychain(_delete(store, NOTIFICATIONS_SECRET))
        return await _change(
            database,
            lambda db: connection.set_notifications(db, None),
            "Notifications disconnected. The notifications token is deleted; revoke it on GitHub "
            "too if you won't use it again.",
        )
