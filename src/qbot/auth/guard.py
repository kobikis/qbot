"""What keeps qbot local: every request must come from this Mac, for a local host name, and every
API route but the login needs a session.
"""

import ipaddress
from collections.abc import Awaitable, Callable
from typing import Annotated
from urllib.parse import urlsplit

from fastapi import Cookie, Depends, HTTPException, Request, Response
from fastapi.responses import JSONResponse, RedirectResponse

from qbot.auth import sessions
from qbot.db import Database
from qbot.deps import ClockDep, DbDep, get_database
from qbot.settings import Settings

SESSION_COOKIE = "qbot_session"
_LOCAL_HOSTNAMES = {"localhost", "127.0.0.1", "::1"}
_UNSAFE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}

NOT_SIGNED_IN = "Sign in to qbot first."


def _is_loopback(address: str) -> bool:
    try:
        return ipaddress.ip_address(address).is_loopback
    except ValueError:
        return False


def _hostname(host_header: str) -> str | None:
    try:
        return urlsplit(f"//{host_header}").hostname
    except ValueError:
        return None


def _refuse(detail: str) -> Response:
    return JSONResponse({"detail": detail}, status_code=403)


Next = Callable[[Request], Awaitable[Response]]


def local_only(settings: Settings) -> Callable[[Request, Next], Awaitable[Response]]:
    """HTTP middleware: refuses other machines, other host names (DNS rebinding, a container
    calling host.docker.internal) and changes sent from another site. The UI at 127.0.0.1 moves to
    localhost, because passkeys need a domain name."""

    async def middleware(request: Request, call_next: Next) -> Response:
        client = request.client.host if request.client is not None else ""
        if not _is_loopback(client):
            return _refuse("qbot only answers on this Mac.")
        hostname = _hostname(request.headers.get("host", ""))
        if hostname not in _LOCAL_HOSTNAMES:
            return _refuse("qbot only answers at localhost.")
        origin = request.headers.get("origin")
        if request.method in _UNSAFE_METHODS and origin is not None and origin != settings.origin:
            return _refuse("Refused: that request came from another site.")
        is_api = request.url.path == "/api" or request.url.path.startswith("/api/")
        if hostname != "localhost" and not is_api and request.method in {"GET", "HEAD"}:
            target = settings.origin + request.url.path
            if request.url.query:
                target += f"?{request.url.query}"
            return RedirectResponse(target, status_code=308)
        return await call_next(request)

    return middleware


def has_session(db: DbDep, clock: ClockDep, token: str | None) -> bool:
    return token is not None and sessions.is_valid(db, token, clock())


def require_session(
    database: Annotated[Database, Depends(get_database)],
    clock: ClockDep,
    token: Annotated[str | None, Cookie(alias=SESSION_COOKIE)] = None,
) -> None:
    """Every API route but the login depends on this. It checks on a connection of its own,
    closed at once: on the route's (`DbDep`), its read would start a snapshot that a write by
    anyone else (a Task's checkpoint) makes stale, and the route's own write would then fail with
    "database is locked" (SQLite WAL can't upgrade a stale read transaction)."""
    with database.connect() as db:
        signed_in = has_session(db, clock, token)
    if not signed_in:
        raise HTTPException(status_code=401, detail=NOT_SIGNED_IN)


SessionRequired = Depends(require_session)
