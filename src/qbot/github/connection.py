"""Settings → GitHub's state in the database: what the token check found, and whether GitHub has
refused a token since. The tokens themselves live only in the Keychain; the `secrets` table
lists them by name (Settings → Secrets), and the card counts as connected only while it does."""

import json
import sqlite3
from dataclasses import asdict, dataclass
from datetime import datetime
from typing import Any, Literal

from qbot.deps import timestamp
from qbot.github.token_check import Grant
from qbot.github.words import (
    CHECKED_PERMISSIONS,
    PERMISSION_WORDS,
    checked_on_words,
    listed,
    permissions_words,
    repos_words,
)

TOKEN_SECRET = "github-token"  # noqa: S105 (a Keychain name, not a secret)
NOTIFICATIONS_SECRET = "github-notifications-token"  # noqa: S105

type Which = Literal["token", "notifications"]
type State = Literal["not-connected", "connected", "needs-attention"]

REFUSED_PROBLEM = (
    "GitHub refused qbot's token: it was revoked, has expired or was deleted. Paste a new token "
    "to connect again."
)
NOTIFICATIONS_REFUSED_PROBLEM = (
    "GitHub refused qbot's notifications token: it was revoked, has expired or was deleted. Add "
    "a new one below."
)


@dataclass(frozen=True)
class Row:
    label: str
    value: str


@dataclass(frozen=True)
class Card:
    state: State
    problem: str | None
    rows: tuple[Row, ...]
    notifications: bool


def _listed(db: sqlite3.Connection, name: str) -> bool:
    return db.execute("SELECT 1 FROM secrets WHERE name = ?", (name,)).fetchone() is not None


def _list_secret(db: sqlite3.Connection, name: str, now: datetime | None) -> None:
    if now is None:
        db.execute("DELETE FROM secrets WHERE name = ?", (name,))
    else:
        db.execute(
            "INSERT INTO secrets (name, updated_at) VALUES (?, ?) "
            "ON CONFLICT (name) DO UPDATE SET updated_at = excluded.updated_at",
            (name, timestamp(now)),
        )


def grant_rows(grant: Grant) -> list[Row]:
    """What the card lists of a checked token, in order."""
    rows = [
        Row("Account", f"@{grant.login}"),
        Row("Repos", repos_words(grant.repos, grant.repo_count, grant.more_repos)),
    ]
    permissions = permissions_words(grant.permissions, grant.empty_repo)
    if permissions is not None:
        rows.append(Row("Permissions", permissions))
    if grant.missing:
        rows.append(Row("Can't read", listed([PERMISSION_WORDS[p] for p in grant.missing])))
    rows.append(Row("Checked on", checked_on_words(grant.checked_on, grant.checked_on_public)))
    return rows


def _grant(found: str) -> Grant | None:
    try:
        data: Any = json.loads(found)
        known = CHECKED_PERMISSIONS
        return Grant(
            login=str(data["login"]),
            repos=tuple(str(r) for r in data["repos"]),
            repo_count=int(data["repo_count"]),
            permissions=tuple(p for p in data["permissions"] if p in known),
            checked_on=str(data["checked_on"]),
            missing=tuple(p for p in data["missing"] if p in known),
            more_repos=data["more_repos"] is True,
            checked_on_public=data["checked_on_public"] is True,
            empty_repo=data["empty_repo"] is True,
        )
    except ValueError, KeyError, TypeError:
        return None


def connected_login(db: sqlite3.Connection) -> str | None:
    row = db.execute("SELECT found FROM github_connection WHERE id = 1").fetchone()
    grant = _grant(row["found"]) if row is not None else None
    return grant.login if grant is not None and _listed(db, TOKEN_SECRET) else None


def card(db: sqlite3.Connection) -> Card:
    row = db.execute("SELECT * FROM github_connection WHERE id = 1").fetchone()
    grant = _grant(row["found"]) if row is not None else None
    if row is None or grant is None or not _listed(db, TOKEN_SECRET):
        return Card("not-connected", None, (), False)
    notifications = row["notifications_at"] is not None and _listed(db, NOTIFICATIONS_SECRET)
    rows = grant_rows(grant)
    rows.append(
        Row("Notifications", "Review requests and mentions" if notifications else "Not connected")
    )
    problem = (
        REFUSED_PROBLEM
        if row["refused_at"] is not None
        else NOTIFICATIONS_REFUSED_PROBLEM
        if notifications and row["notifications_refused_at"] is not None
        else None
    )
    return Card(
        "needs-attention" if problem is not None else "connected",
        problem,
        tuple(rows),
        notifications,
    )


def connect(db: sqlite3.Connection, grant: Grant, now: datetime) -> None:
    """GitHub's token was kept: what its check found replaces the last, and any refusal is gone.
    A notifications token kept before stays."""
    db.execute(
        "INSERT INTO github_connection (id, found, connected_at) VALUES (1, ?, ?) "
        "ON CONFLICT (id) DO UPDATE SET found = excluded.found, "
        "connected_at = excluded.connected_at, refused_at = NULL",
        (json.dumps(asdict(grant)), timestamp(now)),
    )
    _list_secret(db, TOKEN_SECRET, now)


def disconnect(db: sqlite3.Connection) -> None:
    db.execute("DELETE FROM github_connection")
    _list_secret(db, TOKEN_SECRET, None)
    _list_secret(db, NOTIFICATIONS_SECRET, None)


def set_notifications(db: sqlite3.Connection, now: datetime | None) -> None:
    """The notifications token was kept (`now`), or deleted (None)."""
    db.execute(
        "UPDATE github_connection SET notifications_at = ?, notifications_refused_at = NULL",
        (None if now is None else timestamp(now),),
    )
    _list_secret(db, NOTIFICATIONS_SECRET, now)


def mark_refused(db: sqlite3.Connection, which: Which, now: datetime) -> None:
    """GitHub refused a token in a Task: the card needs the Owner's attention."""
    if which == "token":
        db.execute(
            "UPDATE github_connection SET refused_at = ? WHERE refused_at IS NULL",
            (timestamp(now),),
        )
    else:
        db.execute(
            "UPDATE github_connection SET notifications_refused_at = ? "
            "WHERE notifications_refused_at IS NULL",
            (timestamp(now),),
        )
