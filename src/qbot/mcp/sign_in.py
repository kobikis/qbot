"""Being signed in to an MCP connection (ADR-0004), and nothing else about one: `SignIns`, which
`qbot.mcp.service` asks for a signed-in session and never sees a credential.

- **Pasted:** a header token, or the OAuth client a connection signs in as.
- **OAuth:** what the Owner may consent to (`choice`), where their browser goes (`start`) and
  what it came back with (`finish`). An attempt waits in memory, ten minutes at most, for one use.
- **`session`:** runs work in a session with the connection's server, its credential added here:
  a header token, or an access token traded for the refresh token, one refresh at a time for each
  connection, and once more with a fresh one when the server refuses it.

Every secret is in the Keychain; an access token is only in memory, until shortly before it
expires. None is logged or in any words.
"""

import asyncio
import json
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Literal, Protocol

import httpx
from pydantic import BaseModel

from qbot.deps import Clock, timestamp
from qbot.mcp import oauth, store
from qbot.mcp.client import McpFailure, Session
from qbot.mcp.client import session as open_session
from qbot.mcp.definitions import canonical, one_line
from qbot.mcp.net import url_host
from qbot.mcp.refused import McpRefused
from qbot.mcp.scopes import Access, Choice, access_given, choice
from qbot.secret_store import SecretError, SecretStore, secret_value_problem

# The page an authorization server sends the Owner's browser back to (a page of the UI, which
# hands the code to `POST /api/mcp/sign-in/finish` with the Owner's session).
MCP_SIGNED_IN_PATH = "/settings/connections/signed-in"
SIGN_IN_SECONDS = 10 * 60
MAX_ATTEMPTS = 5
# A connection added with no sign-in whose server asks for OAuth (qbot#78).
NEEDS_OAUTH = "This server needs an OAuth sign-in. Remove it and add it again with Sign-in: OAuth."
NO_READ_ONLY = (
    "{name}'s server offers no read-only access qbot can tell apart, so it can only be signed in "
    "to with full access."
)
TOKEN_LIMIT = 4096
CLIENT_LIMIT = 1024
EXPIRY_MARGIN = 60.0
HEADER_LIMIT = 64
RESERVED_HEADERS = frozenset(
    {
        "accept",
        "accept-encoding",
        "connection",
        "content-encoding",
        "content-length",
        "content-type",
        "cookie",
        "expect",
        "host",
        "keep-alive",
        "mcp-protocol-version",
        "mcp-session-id",
        "proxy-authorization",
        "te",
        "trailer",
        "transfer-encoding",
        "upgrade",
        "user-agent",
    }
)


def _secret(name: str, kind: str) -> str:
    return f"mcp-{name}-{kind}"


SECRET_KINDS = ("token", "oauth-pasted", "oauth-grant", "oauth-refresh")


def header_problem(header: str) -> str | None:
    if not header or len(header) > HEADER_LIMIT or not all(c.isalnum() or c == "-" for c in header):
        return (
            "A header's name may hold only letters, digits and - (such as X-Api-Key), at most "
            f"{HEADER_LIMIT} characters."
        )
    if not header.isascii():
        return "A header's name must be plain ASCII."
    if header.lower() in RESERVED_HEADERS:
        return (
            f"{header} is a header qbot sets itself: name the one your server reads its token from."
        )
    return None


def check_token(token: str | None) -> str:
    if not token:
        raise McpRefused("Paste the token the MCP server gave you.")
    if len(token) > TOKEN_LIMIT:
        raise McpRefused(f"A token can be at most {TOKEN_LIMIT} characters.")
    if (value_problem := secret_value_problem(token)) is not None:
        raise McpRefused(value_problem)
    return token


def check_client(client_id: str | None, client_secret: str | None) -> None:
    if client_secret and not client_id:
        raise McpRefused("Paste the client ID with its secret.")
    for value in (client_id, client_secret):
        if value:
            if len(value) > CLIENT_LIMIT:
                raise McpRefused(f"A client ID or secret can be at most {CLIENT_LIMIT} characters.")
            if (value_problem := secret_value_problem(value)) is not None:
                raise McpRefused(value_problem)


@dataclass(frozen=True)
class _Attempt:
    name: str
    url: str
    verifier: str
    redirect_uri: str
    discovery: oauth.Discovery
    client: oauth.Client
    access: Access
    scopes: tuple[str, ...]
    expires: float


@dataclass
class _AccessToken:
    token: str
    expires_at: float


type SignInOutcome = Literal["connected", "denied", "expired", "failed"]


class SignInFinished(BaseModel):
    name: str | None
    outcome: SignInOutcome
    words: str


class Write(Protocol):
    """Writes to the app's database, and has the connections' cache follow."""

    async def __call__[T](self, work: Callable[[Any], T]) -> T: ...


def _oauth_name(connection: store.Connection) -> str:
    if connection.sign_in != "oauth":
        raise McpRefused(f"{connection.name} doesn't sign in with OAuth.")
    return connection.name


class SignIns:
    def __init__(
        self,
        *,
        secret_store: SecretStore,
        clock: Clock,
        redirect_uri: str,
        http: Callable[[], httpx.AsyncClient],
        browser_url: Callable[[str], str],
        find: Callable[[str], store.Connection | None],
        write: Write,
    ) -> None:
        self._secret_store = secret_store
        self._clock = clock
        self._redirect_uri = redirect_uri
        self._http = http
        self._browser_url = browser_url
        self._find = find
        self._write = write
        self._attempts: dict[str, _Attempt] = {}
        self._access_tokens: dict[str, _AccessToken] = {}
        self._refreshing: dict[tuple[int, str], asyncio.Lock] = {}

    # --- Secrets, in the Keychain ---

    async def _secret(self, name: str, kind: str) -> str | None:
        try:
            return await asyncio.to_thread(self._secret_store.read, _secret(name, kind))
        except SecretError:
            return None

    async def _keep(self, name: str, kind: str, value: str) -> None:
        try:
            await asyncio.to_thread(self._secret_store.write, _secret(name, kind), value)
        except SecretError as error:
            raise McpRefused(f"qbot couldn't keep it in the Keychain: {error}", 502) from None

    async def forget(self, name: str) -> None:
        """Forgets everything of `name`'s sign-in: its secrets in the Keychain, the access token
        held, and any sign-in under way."""
        for kind in SECRET_KINDS:
            try:
                await asyncio.to_thread(self._secret_store.delete, _secret(name, kind))
            except SecretError as error:
                raise McpRefused(
                    f"qbot couldn't delete the connection's secrets from the Keychain: {error}",
                    502,
                ) from None
        self._access_tokens.pop(name, None)
        for state, attempt in list(self._attempts.items()):
            if attempt.name == name:
                del self._attempts[state]

    async def keep_token(self, name: str, token: str | None) -> None:
        """Keeps the token the Owner pasted for a header-token connection."""
        await self._keep(name, "token", check_token(token))

    async def keep_client(self, name: str, client_id: str, client_secret: str | None) -> None:
        """Keeps the OAuth client the Owner pasted, which `name` signs in as."""
        check_client(client_id, client_secret)
        pasted = canonical({"clientId": client_id, "clientSecret": client_secret or None})
        await self._keep(name, "oauth-pasted", pasted)

    # --- OAuth sign-in ---

    async def _failed(self, name: str, problem: oauth.OAuthProblem) -> McpRefused:
        words = str(problem)
        await self._write(lambda db: store.sign_in_failed(db, name, words))
        return McpRefused(words)

    async def choice(self, connection: store.Connection) -> Choice:
        """What the Owner may let qbot sign in to `connection` with, as its server offers now."""
        name = _oauth_name(connection)
        try:
            async with self._http() as http:
                discovery = await oauth.discover(http, connection.url)
        except oauth.OAuthProblem as problem:
            raise await self._failed(name, problem) from None
        return choice(discovery.scopes)

    async def start(self, connection: store.Connection, access: Access) -> str:
        """Where to send the Owner's browser to consent to `access`. The attempt (state, PKCE
        verifier) waits in memory for `finish`, ten minutes at most."""
        name = _oauth_name(connection)
        try:
            async with self._http() as http:
                discovery = await oauth.discover(http, connection.url)
                offered = choice(discovery.scopes)
                scopes = offered.read_only if access == "read-only" else offered.full
                if scopes is None:
                    raise McpRefused(NO_READ_ONLY.format(name=name))
                pasted = await self._secret(name, "oauth-pasted")
                held = oauth.Grant.from_text(await self._secret(name, "oauth-grant"))
                if pasted is not None:
                    value: dict[str, Any] = json.loads(pasted)
                    client = oauth.pasted_client(
                        str(value["clientId"]), value.get("clientSecret"), discovery
                    )
                elif (
                    held is not None
                    and held.client.registered
                    and held.issuer == discovery.issuer
                    and held.redirect_uri == self._redirect_uri
                ):
                    client = held.client
                else:
                    client = await oauth.register(http, discovery, self._redirect_uri)
        except oauth.OAuthProblem as problem:
            raise await self._failed(name, problem) from None
        state = oauth.random_value()
        verifier = oauth.random_value()
        self._attempts[state] = _Attempt(
            name=name,
            url=connection.url,
            verifier=verifier,
            redirect_uri=self._redirect_uri,
            discovery=discovery,
            client=client,
            access=access,
            scopes=scopes,
            expires=time.monotonic() + SIGN_IN_SECONDS,
        )
        while len(self._attempts) > MAX_ATTEMPTS:
            del self._attempts[next(iter(self._attempts))]
        return self._browser_url(
            oauth.authorization_url(
                discovery,
                client,
                scopes=scopes,
                redirect_uri=self._redirect_uri,
                state=state,
                verifier=verifier,
            )
        )

    async def finish(
        self,
        *,
        state: str,
        code: str | None,
        error: str | None,
        error_description: str | None,
        issuer: str | None,
    ) -> SignInFinished:
        """The authorization server sent the Owner's browser back: one use of the attempt,
        within ten minutes, from the issuer it went to. The code is traded for a refresh token,
        kept in the Keychain."""
        attempt = self._attempts.pop(state, None)
        if attempt is None:
            return SignInFinished(
                name=None,
                outcome="expired",
                words="That sign-in had expired or was already used. Press Connect to try again.",
            )
        name = attempt.name

        async def failed(outcome: SignInOutcome, words: str) -> SignInFinished:
            if self._find(name) is not None:
                await self._write(lambda db: store.sign_in_failed(db, name, words))
            return SignInFinished(name=name, outcome=outcome, words=words)

        if time.monotonic() > attempt.expires:
            return await failed(
                "expired",
                "The sign-in took longer than ten minutes, so it was dropped. Press Connect to "
                "try again.",
            )
        issuer_host = url_host(attempt.discovery.issuer)
        if error is not None:
            if error == "access_denied":
                return await failed("denied", f"You didn't let qbot sign in to {name}.")
            said = one_line(f"{error} {error_description or ''}", 200)
            return await failed("failed", f"{issuer_host} didn't sign qbot in: {said}.")
        if issuer is not None and issuer.rstrip("/") != attempt.discovery.issuer.rstrip("/"):
            return await failed(
                "failed",
                "The sign-in came back from another authorization server than the one qbot sent "
                "you to, so it was dropped.",
            )
        if not code:
            return await failed(
                "failed", f"{issuer_host} sent no authorization code back. Press Connect again."
            )
        current = self._find(name)
        if current is None or current.url != attempt.url or current.sign_in != "oauth":
            return SignInFinished(
                name=name,
                outcome="failed",
                words=f"{name} changed while you signed in, so the sign-in was dropped.",
            )
        grant = oauth.Grant(
            client=attempt.client,
            issuer=attempt.discovery.issuer,
            token_endpoint=attempt.discovery.token_endpoint,
            resource=attempt.discovery.resource,
            redirect_uri=attempt.redirect_uri,
        )
        try:
            async with self._http() as http:
                redeemed = await oauth.redeem(http, grant, code=code, verifier=attempt.verifier)
        except oauth.OAuthProblem as problem:
            return await failed("failed", str(problem))
        await self._keep(name, "oauth-grant", grant.to_text())
        await self._keep(name, "oauth-refresh", redeemed.refresh_token)
        self._access_tokens.pop(name, None)
        now = timestamp(self._clock())
        granted = attempt.scopes if redeemed.granted is None else redeemed.granted
        access = access_given(attempt.access, asked=attempt.scopes, granted=granted)
        await self._write(
            lambda db: store.signed_in(
                db, name, issuer=grant.issuer, access=access, granted=granted, now=now
            )
        )
        return SignInFinished(
            name=name,
            outcome="connected",
            words=f"Signed in to {name}. qbot lists its tools now.",
        )

    # --- A signed-in session ---

    async def _headers(self, connection: store.Connection, *, fresh: bool) -> dict[str, str]:
        """The connection's credential, as headers. Never logged, never in words."""
        name = connection.name
        if connection.sign_in == "none":
            return {}
        if connection.sign_in == "header-token":
            token = await self._secret(name, "token")
            if token is None:
                raise McpFailure(
                    "server-refused",
                    f"qbot has no token for {name} in the Keychain. Paste its token on its card "
                    "in Settings → Connections.",
                )
            if connection.header is None:
                return {"authorization": f"Bearer {token}"}
            return {connection.header: token}
        return {"authorization": f"Bearer {await self._access_token(connection, fresh=fresh)}"}

    async def _access_token(self, connection: store.Connection, *, fresh: bool) -> str:
        name = connection.name
        # One refresh at a time per connection (a rotated refresh token is spent once). Keyed by
        # the loop too: tests run the gateway on a loop of its own.
        key = (id(asyncio.get_running_loop()), name)
        lock = self._refreshing.setdefault(key, asyncio.Lock())
        async with lock:
            held = self._access_tokens.get(name)
            if (
                not fresh
                and held is not None
                and held.expires_at - EXPIRY_MARGIN > time.monotonic()
            ):
                return held.token
            refresh_token = await self._secret(name, "oauth-refresh")
            grant = oauth.Grant.from_text(await self._secret(name, "oauth-grant"))
            if refresh_token is None or grant is None:
                raise McpFailure(
                    "server-refused",
                    f"qbot has no sign-in for {name} in the Keychain. Press Connect to sign in.",
                )
            try:
                async with self._http() as http:
                    access = await oauth.refresh(http, grant, refresh_token)
            except oauth.SignInExpired as expired:
                words = str(expired)
                await self._write(lambda db: store.signed_out(db, name, words))
                raise McpFailure("server-refused", words) from None
            except oauth.OAuthProblem as problem:
                raise McpFailure("unreachable", str(problem)) from None
            if access.rotated is not None:
                await self._keep(name, "oauth-refresh", access.rotated)
            self._access_tokens[name] = _AccessToken(
                token=access.token,
                expires_at=time.monotonic() + access.expires_in,
            )
            return access.token

    async def session[T](
        self, connection: store.Connection, work: Callable[[Session], Awaitable[T]]
    ) -> T:
        """Runs `work` in a session with the connection's server, signed in. An OAuth access
        token the server refuses is refreshed once."""
        for attempt in range(2):
            fresh = attempt == 1
            headers = await self._headers(connection, fresh=fresh)
            try:
                async with (
                    self._http() as http,
                    open_session(http, connection.url, headers) as opened,
                ):
                    return await work(opened)
            except McpFailure as failure:
                if (
                    failure.refusal == "server-refused"
                    and connection.sign_in == "oauth"
                    and not fresh
                ):
                    self._access_tokens.pop(connection.name, None)
                    continue
                if failure.offers_oauth and connection.sign_in == "none":
                    raise McpFailure("server-refused", NEEDS_OAUTH) from None
                raise
        raise AssertionError("unreachable")
