"""GitHub's REST API as qbot reaches it: GETs only, to api.github.com only, never following a
redirect. Tests hand `GitHubApi` a fake GitHub's transport (`tests/support/fake_github.py`)."""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, cast

import httpx

GITHUB_API = "https://api.github.com"
API_VERSION = "2022-11-28"
USER_AGENT = "qbot"
TIMEOUT_SECONDS = 10.0

CONNECT_HINT = "The Owner can connect GitHub in qbot's Settings → GitHub."
OFF_THE_LIST = "qbot only reads GitHub: it sends GETs on its allow-list and nothing else."
REFUSED = "GitHub refused qbot's token: it was revoked, has expired or was deleted."
NOTIFICATIONS_REFUSED = (
    "GitHub refused qbot's notifications token: it was revoked, has expired or was deleted."
)
NOTIFICATIONS_SCOPE = (
    "qbot's notifications token isn't a classic token with only the notifications scope, so "
    "qbot won't use it."
)
UNREACHABLE = "GitHub didn't answer. Try again in a moment."


class GitHubProblem(Exception):
    """A read GitHub didn't answer with what was asked: in words for the model, never a token."""

    def __init__(self, words: str) -> None:
        super().__init__(words)
        self.words = words


class GitHubUnreachable(GitHubProblem):
    """GitHub couldn't be reached, or didn't answer in time."""


class NotConnected(GitHubProblem):
    """qbot holds no token for this read, or GitHub refused the one it holds."""


class NoToken(NotConnected):
    """GitHub isn't connected: qbot holds no GitHub token."""


@dataclass(frozen=True)
class Answer:
    status: int
    # A classic token's scopes (`X-OAuth-Scopes`), which GitHub sends for classic tokens only.
    scopes: str | None
    body: Any


def json_field(body: Any, name: str) -> Any:
    """`body[name]` when GitHub answered a JSON object, else None."""
    return cast(dict[str, Any], body).get(name) if isinstance(body, dict) else None


def oauth_scopes(header: str | None) -> list[str]:
    return [scope.strip() for scope in (header or "").split(",") if scope.strip()]


class GitHubApi:
    """GitHub's REST API, read with a token: GETs only, no redirects followed."""

    def __init__(self, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._client = httpx.AsyncClient(
            base_url=GITHUB_API,
            transport=transport,
            follow_redirects=False,
            timeout=TIMEOUT_SECONDS,
        )

    async def get(self, path: str, token: str, query: Mapping[str, str] | None = None) -> Answer:
        try:
            response = await self._client.get(
                path,
                params=dict(query or {}),
                headers={
                    "authorization": f"Bearer {token}",
                    "accept": "application/vnd.github+json",
                    "x-github-api-version": API_VERSION,
                    "user-agent": USER_AGENT,
                },
            )
        except httpx.HTTPError as error:
            raise GitHubUnreachable(UNREACHABLE) from error
        try:
            body: Any = response.json()
        except ValueError:
            body = None
        return Answer(response.status_code, response.headers.get("x-oauth-scopes"), body)

    async def aclose(self) -> None:
        await self._client.aclose()
