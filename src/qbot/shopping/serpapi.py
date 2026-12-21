"""SerpApi as qbot reaches it (qbot#49): Google Flights, Google Hotels and Google Shopping results
as JSON, with the Owner's key from the Keychain (`serpapi-api-key`, saved in Settings → Secrets).

It runs in the app, on the gateway's side, so the key never reaches the agent (ADR-0001). It makes
GETs to serpapi.com's search and account calls only, never following a redirect. SerpApi takes
the key in the query, so an error never repeats the address, and nothing here logs one. Tests hand
`SerpApi` a fake's transport (`tests/support/fake_serpapi.py`).
"""

import asyncio
import logging
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Literal, cast

import httpx

from qbot.secret_store import SecretError, SecretStore

log = logging.getLogger("qbot.shopping")

SERPAPI = "https://serpapi.com"
KEY_SECRET = "serpapi-api-key"  # noqa: S105 (a Keychain name, not a secret)
TIMEOUT_SECONDS = 60.0

type Engine = Literal["google_flights", "google_hotels", "google_shopping"]

NO_KEY = (
    "SerpApi isn't set up: the Owner can save their SerpApi key as serpapi-api-key in Settings → "
    "Secrets."
)
REFUSED = "SerpApi refused qbot's key: it is wrong or was revoked."
UNREACHABLE = "SerpApi didn't answer. Try again in a moment."


class SerpApiProblem(Exception):
    """SerpApi couldn't answer what was asked: in words, never the key or the address."""

    def __init__(self, words: str) -> None:
        super().__init__(words)
        self.words = words


@dataclass(frozen=True)
class Account:
    plan: str
    searches_left: int | None


def _object(body: Any) -> dict[str, Any]:
    return cast(dict[str, Any], body) if isinstance(body, dict) else {}


class SerpApi:
    def __init__(
        self, secret_store: SecretStore, transport: httpx.AsyncBaseTransport | None = None
    ):
        self.secret_store = secret_store
        self._client = httpx.AsyncClient(
            base_url=SERPAPI,
            transport=transport,
            timeout=TIMEOUT_SECONDS,
            follow_redirects=False,
            headers={"user-agent": "qbot"},
        )

    async def aclose(self) -> None:
        await self._client.aclose()

    async def _key(self) -> str:
        try:
            key = await asyncio.to_thread(self.secret_store.read, KEY_SECRET)
        except SecretError:
            key = None
        if not key:
            raise SerpApiProblem(NO_KEY)
        return key

    async def _get(self, path: str, params: Mapping[str, str]) -> dict[str, Any]:
        key = await self._key()
        try:
            response = await self._client.get(path, params={**params, "api_key": key})
        except httpx.HTTPError:
            raise SerpApiProblem(UNREACHABLE) from None
        try:
            body = _object(response.json())
        except ValueError:
            body = {}
        if response.status_code in (401, 403):
            raise SerpApiProblem(REFUSED)
        if response.status_code != 200:
            error = body.get("error")
            said = f": {str(error)[:300]}" if isinstance(error, str) else "."
            raise SerpApiProblem(f"SerpApi answered {response.status_code}{said}")
        return body

    async def search(self, engine: Engine, params: Mapping[str, str]) -> dict[str, Any]:
        """SerpApi's results for one search. A search Google found nothing for is an empty
        answer, not a problem."""
        body = await self._get("/search.json", {"engine": engine, **params})
        error = body.get("error")
        if isinstance(error, str) and "hasn't returned any results" not in error:
            raise SerpApiProblem(f"SerpApi said: {error[:300]}")
        log.info("searched %s on SerpApi", engine)
        return body

    async def account(self) -> Account:
        """The plan the key is on and the searches left this month (SerpApi's free account call)."""
        body = await self._get("/account.json", {})
        plan = body.get("plan_name")
        left = body.get("total_searches_left")
        return Account(
            plan=plan if isinstance(plan, str) else "unknown",
            searches_left=left if isinstance(left, int) else None,
        )
