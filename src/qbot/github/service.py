"""The app's GitHub: it holds nothing itself, reading the Owner's tokens from the Keychain for each
read, and makes only the reads on the allow-list (`qbot.github.allow_list`): with the GitHub
token, or, for the notifications, with the notifications token alone. It runs in the app (the
gateway's side), so no token ever reaches the agent (ADR-0001). `app.state.github` is the one the
app uses: the gateway tools (`qbot.github.gateway_tools`) and Settings → GitHub's routes reach it
there, and so can a Watch (`qbot.github.reads` takes it).
"""

import asyncio
import logging
from collections.abc import Mapping
from datetime import datetime
from typing import Any

from qbot.db import Database
from qbot.deps import Clock
from qbot.github import connection
from qbot.github.allow_list import notifications_path, read_allowed
from qbot.github.client import (
    CONNECT_HINT,
    NOTIFICATIONS_REFUSED,
    NOTIFICATIONS_SCOPE,
    OFF_THE_LIST,
    REFUSED,
    GitHubApi,
    GitHubProblem,
    NotConnected,
    NoToken,
    json_field,
    oauth_scopes,
)
from qbot.github.connection import NOTIFICATIONS_SECRET, TOKEN_SECRET
from qbot.secret_store import SecretError, SecretStore

log = logging.getLogger("qbot.github")


def _message(body: Any) -> str:
    message = json_field(body, "message")
    return f": {message[:300]}" if isinstance(message, str) else "."


class GitHub:
    """The app's GitHub: allow-listed reads with the Owner's tokens from the Keychain. When GitHub
    refuses a token, the card says so (`connection.mark_refused`) until it is connected again."""

    def __init__(
        self, api: GitHubApi, secret_store: SecretStore, database: Database, clock: Clock
    ) -> None:
        self.api = api
        self.secret_store = secret_store
        self.database = database
        self.clock = clock
        # Changes from Settings → GitHub, one at a time.
        self.changing = asyncio.Lock()

    async def _token(self, name: str) -> str | None:
        try:
            return await asyncio.to_thread(self.secret_store.read, name)
        except SecretError:
            return None

    async def _mark_refused(self, which: connection.Which) -> None:
        now: datetime = self.clock()

        def mark() -> None:
            with self.database.connect() as db:
                connection.mark_refused(db, which, now)

        await asyncio.to_thread(mark)

    async def read(self, path: str, query: Mapping[str, str] | None = None) -> Any:
        """GitHub's JSON answer to a GET on the allow-list, with the Owner's GitHub token."""
        if not read_allowed(path):
            log.warning("refused a GitHub read off the allow-list: %s", path[:200])
            raise GitHubProblem(OFF_THE_LIST)
        token = await self._token(TOKEN_SECRET)
        if not token:
            raise NoToken(f"GitHub isn't connected. {CONNECT_HINT}")
        answer = await self.api.get(path, token, query)
        if answer.status == 401:
            await self._mark_refused("token")
            raise NotConnected(f"{REFUSED} {CONNECT_HINT}")
        if answer.status != 200:
            raise GitHubProblem(f"GitHub answered {answer.status} to {path}{_message(answer.body)}")
        log.info("read GET %s from GitHub", path)
        return answer.body

    async def notifications(self, query: Mapping[str, str] | None = None) -> Any:
        """GitHub's notifications, with the notifications token alone, and only while GitHub says
        that token is a classic one with nothing but the `notifications` scope."""
        path = "/notifications"
        if not notifications_path(path):
            raise GitHubProblem(OFF_THE_LIST)
        token = await self._token(NOTIFICATIONS_SECRET)
        if not token:
            raise NotConnected(
                "GitHub notifications aren't connected, so I can't list your review requests and "
                "mentions. The Owner can add a notifications token in qbot's Settings → GitHub."
            )
        answer = await self.api.get(path, token, query)
        if answer.status == 401:
            await self._mark_refused("notifications")
            raise NotConnected(
                f"{NOTIFICATIONS_REFUSED} The Owner can add a new notifications token in qbot's "
                "Settings → GitHub."
            )
        if oauth_scopes(answer.scopes) != ["notifications"]:
            raise NotConnected(NOTIFICATIONS_SCOPE)
        if answer.status != 200:
            raise GitHubProblem(f"GitHub answered {answer.status} to {path}{_message(answer.body)}")
        log.info("read GET %s from GitHub", path)
        return answer.body
