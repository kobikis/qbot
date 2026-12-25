"""An MCP connection's OAuth sign-in, as MCP's authorization spec has a client do it (ported from
software-factory's mcp-oauth, ADR-0004):

- read the server's protected-resource metadata (RFC 9728), then its authorization server's
  (RFC 8414, or OpenID Connect discovery);
- register qbot as a client when the server offers dynamic registration (RFC 7591), or use the
  client ID (and secret) the Owner pasted;
- send the Owner's browser to consent with PKCE (S256), state and the resource indicator
  (RFC 8707), and trade the code for a refresh token;
- ask for the scopes the Owner chose, and no others (`qbot.mcp.scopes`), and read which the
  server granted;
- trade the refresh token for short-lived access tokens when a call needs one.

Every URL is HTTPS on the public internet (`qbot.mcp.net`) and no redirect is followed, so a
server's metadata can't point qbot at this Mac or the LAN. No token is ever logged or put in an
error's words; what a server says is cut to one short line.
"""

import base64
import hashlib
import json
import secrets
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal, cast
from urllib.parse import quote, urlencode, urlsplit

import httpx

from qbot.mcp.definitions import one_line
from qbot.mcp.net import url_problem

type ClientAuth = Literal["none", "client_secret_basic", "client_secret_post"]

CLIENT_NAME = "qbot"
MAX_ANSWER = 256_000
SCOPE_LIMIT = 300
MAX_SCOPES = 200
GOOGLE_ISSUER = "https://accounts.google.com"
# A value the Keychain keeps: one line of printable ASCII, no space at either end.
_KEEPABLE_LIMIT = 8192


class OAuthProblem(Exception):
    """Why a step of the sign-in failed, in words for the Owner. Never a token or a secret."""


class SignInExpired(OAuthProblem):
    """The authorization server refused the refresh token: the Owner signs in again."""


@dataclass(frozen=True)
class Discovery:
    resource: str
    issuer: str
    authorization_endpoint: str
    token_endpoint: str
    registration_endpoint: str | None
    scopes: tuple[str, ...]
    auth_methods: tuple[str, ...]


@dataclass(frozen=True)
class Client:
    """A client of the authorization server: registered by qbot, or pasted by the Owner."""

    client_id: str
    client_secret: str | None
    auth: ClientAuth
    registered: bool


@dataclass(frozen=True)
class Grant:
    """What a signed-in connection keeps (in the Keychain, as one line of JSON): the client,
    and where and for what its refresh token is redeemed."""

    client: Client
    issuer: str
    token_endpoint: str
    resource: str
    redirect_uri: str

    def to_text(self) -> str:
        return json.dumps(
            {
                "clientId": self.client.client_id,
                "clientSecret": self.client.client_secret,
                "auth": self.client.auth,
                "registered": self.client.registered,
                "issuer": self.issuer,
                "tokenEndpoint": self.token_endpoint,
                "resource": self.resource,
                "redirectUri": self.redirect_uri,
            },
            ensure_ascii=True,
            separators=(",", ":"),
        )

    @staticmethod
    def from_text(text: str | None) -> Grant | None:
        if not text:
            return None
        try:
            value: dict[str, Any] = json.loads(text)
            auth: Any = value["auth"]
            if auth not in ("none", "client_secret_basic", "client_secret_post"):
                return None
            return Grant(
                client=Client(
                    client_id=str(value["clientId"]),
                    client_secret=value.get("clientSecret"),
                    auth=auth,
                    registered=bool(value["registered"]),
                ),
                issuer=str(value["issuer"]),
                token_endpoint=str(value["tokenEndpoint"]),
                resource=str(value["resource"]),
                redirect_uri=str(value["redirectUri"]),
            )
        except ValueError, KeyError, TypeError:
            return None


def random_value() -> str:
    """256 random bits, base64url: a state, a PKCE verifier."""
    return secrets.token_urlsafe(32)


def code_challenge(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode()).digest()
    return base64.urlsafe_b64encode(digest).decode().rstrip("=")


def _host(url: str) -> str:
    try:
        return urlsplit(url).netloc or url[:80]
    except ValueError:
        return url[:80]


def _https(value: Any) -> str | None:
    if not isinstance(value, str) or url_problem(value) is not None:
        return None
    return value


def _keepable(value: Any, limit: int = _KEEPABLE_LIMIT) -> bool:
    return (
        isinstance(value, str)
        and 0 < len(value) <= limit
        and value.isascii()
        and value.isprintable()
        and value.strip() == value
    )


def _strings(value: Any) -> list[str]:
    return (
        [v for v in cast(list[Any], value) if isinstance(v, str)] if isinstance(value, list) else []
    )


def _is_scope(value: str) -> bool:
    """A scope as RFC 6749 writes one: printable ASCII with no space, quote or backslash."""
    return (
        0 < len(value) <= SCOPE_LIMIT
        and value.isascii()
        and value.isprintable()
        and not any(character in value for character in ' "\\')
    )


async def _send(
    http: httpx.AsyncClient,
    method: str,
    url: str,
    *,
    headers: dict[str, str] | None = None,
    content: str | None = None,
) -> tuple[int, dict[str, Any] | None]:
    problem = url_problem(url, "A sign-in URL")
    if problem is not None:
        raise OAuthProblem(
            f"The sign-in metadata pointed at {_host(url)}, which qbot won't reach: {problem}"
        )
    try:
        async with http.stream(
            method,
            url,
            headers={"accept": "application/json", **(headers or {})},
            content=content,
        ) as response:
            data = b""
            async for chunk in response.aiter_bytes():
                data += chunk
                if len(data) > MAX_ANSWER:
                    raise OAuthProblem(f"{_host(url)} answered with too much.")
            status = response.status_code
    except httpx.HTTPError:
        raise OAuthProblem(f"qbot couldn't reach {_host(url)}.") from None
    try:
        parsed: Any = json.loads(data)
    except ValueError:
        parsed = None
    return status, cast(dict[str, Any], parsed) if isinstance(parsed, dict) else None


async def _first(
    http: httpx.AsyncClient, urls: list[str], ok: Callable[[dict[str, Any]], bool]
) -> dict[str, Any] | None:
    for url in urls:
        status, json_value = await _send(http, "GET", url)
        if status == 200 and json_value is not None and ok(json_value):
            return json_value
    return None


def _resource_urls(server: str) -> list[str]:
    parts = urlsplit(server)
    root = f"https://{parts.netloc}/.well-known/oauth-protected-resource"
    path = parts.path.rstrip("/")
    return [f"{root}{path}", root] if path else [root]


def _issuer_urls(issuer: str) -> list[str]:
    parts = urlsplit(issuer)
    origin = f"https://{parts.netloc}"
    path = parts.path.rstrip("/")
    if not path:
        return [
            f"{origin}/.well-known/oauth-authorization-server",
            f"{origin}/.well-known/openid-configuration",
        ]
    return [
        f"{origin}/.well-known/oauth-authorization-server{path}",
        f"{origin}/.well-known/openid-configuration{path}",
        f"{origin}{path}/.well-known/openid-configuration",
    ]


def _same_issuer(a: str, b: str) -> bool:
    return a.rstrip("/") == b.rstrip("/")


def _names_servers(metadata: dict[str, Any]) -> bool:
    return bool(_strings(metadata.get("authorization_servers")))


def _issued_by(metadata: dict[str, Any], issuer: str) -> bool:
    named: Any = metadata.get("issuer")
    return isinstance(named, str) and _same_issuer(named, issuer)


async def discover(http: httpx.AsyncClient, server: str) -> Discovery:
    """Where to sign in to the MCP server at `server`, as its metadata says."""
    host = _host(server)
    resource_meta = await _first(http, _resource_urls(server), _names_servers)
    if resource_meta is None:
        raise OAuthProblem(
            f"{host} publishes no OAuth metadata (/.well-known/oauth-protected-resource), so it "
            "can't be connected with OAuth. Try a header token, or no sign-in."
        )
    named: Any = resource_meta.get("resource")
    resource = server
    if named is not None:
        if _https(named) is None or urlsplit(str(named)).netloc != urlsplit(server).netloc:
            raise OAuthProblem(
                f"{host}'s sign-in metadata names another server as its resource, so qbot won't "
                "sign in with it."
            )
        resource = str(named)
    issuer_text = _strings(resource_meta.get("authorization_servers"))[0]
    if _https(issuer_text) is None:
        raise OAuthProblem(
            f"{host} names an authorization server that isn't HTTPS on the public internet "
            f"({_host(issuer_text)})."
        )
    metadata = await _first(
        http,
        _issuer_urls(issuer_text),
        lambda found: _issued_by(found, issuer_text),
    )
    issuer_host = _host(issuer_text)
    if metadata is None:
        raise OAuthProblem(
            f"{issuer_host} publishes no authorization server metadata qbot could read, so it "
            "can't sign in there."
        )
    authorize = _https(metadata.get("authorization_endpoint"))
    token = _https(metadata.get("token_endpoint"))
    if authorize is None or token is None:
        raise OAuthProblem(
            f"{issuer_host}'s metadata names no HTTPS authorization and token endpoints, so qbot "
            "can't sign in there."
        )
    if "S256" not in _strings(metadata.get("code_challenge_methods_supported")):
        raise OAuthProblem(
            f"{issuer_host} doesn't offer PKCE (S256), which MCP's sign-in needs, so qbot won't "
            "sign in there."
        )
    registration_value: Any = metadata.get("registration_endpoint")
    registration = None if registration_value is None else _https(registration_value)
    asked = [s for s in _strings(resource_meta.get("scopes_supported")) if _is_scope(s)]
    if "offline_access" in _strings(metadata.get("scopes_supported")) and (
        "offline_access" not in asked
    ):
        asked.append("offline_access")
    methods: Any = metadata.get("token_endpoint_auth_methods_supported")
    return Discovery(
        resource=resource,
        issuer=issuer_text,
        authorization_endpoint=authorize,
        token_endpoint=token,
        registration_endpoint=registration,
        scopes=tuple(asked),
        auth_methods=tuple(_strings(methods)) if methods is not None else ("client_secret_basic",),
    )


def pasted_client(client_id: str, client_secret: str | None, discovery: Discovery) -> Client:
    """A client the Owner pasted: a public client without a secret; else the way the server
    prefers (Basic first)."""
    if not client_secret:
        return Client(client_id=client_id, client_secret=None, auth="none", registered=False)
    auth: ClientAuth = (
        "client_secret_post"
        if "client_secret_post" in discovery.auth_methods
        and "client_secret_basic" not in discovery.auth_methods
        else "client_secret_basic"
    )
    return Client(client_id=client_id, client_secret=client_secret, auth=auth, registered=False)


async def register(http: httpx.AsyncClient, discovery: Discovery, redirect_uri: str) -> Client:
    """Registers qbot as a public client with `redirect_uri` (dynamic client registration)."""
    host = _host(discovery.issuer)
    if discovery.registration_endpoint is None:
        raise OAuthProblem(
            f"{host} doesn't register clients by itself. Register qbot with it (redirect URI "
            f"{redirect_uri}) and paste the client ID (and secret, if it gave one)."
        )
    body: dict[str, Any] = {
        "client_name": CLIENT_NAME,
        "redirect_uris": [redirect_uri],
        "grant_types": ["authorization_code", "refresh_token"],
        "response_types": ["code"],
        "token_endpoint_auth_method": "none",
    }
    if discovery.scopes:
        # The most qbot may ever ask as this client; each sign-in asks for what the Owner chose.
        body["scope"] = " ".join(discovery.scopes)
    status, answer = await _send(
        http,
        "POST",
        discovery.registration_endpoint,
        headers={"content-type": "application/json"},
        content=json.dumps(body),
    )
    if status not in (200, 201):
        why = _said(answer)
        raise OAuthProblem(
            f"{host} refused to register qbot as a client ({status}{': ' + why if why else ''})."
        )
    client_id: Any = (answer or {}).get("client_id")
    client_secret: Any = (answer or {}).get("client_secret")
    if not _keepable(client_id, 1024) or (
        client_secret is not None and not _keepable(client_secret, 1024)
    ):
        raise OAuthProblem(f"{host}'s client registration wasn't one qbot could keep.")
    if client_secret is None:
        return Client(client_id=client_id, client_secret=None, auth="none", registered=True)
    named: Any = (answer or {}).get("token_endpoint_auth_method")
    auth: ClientAuth = (
        "client_secret_post" if named == "client_secret_post" else "client_secret_basic"
    )
    return Client(client_id=client_id, client_secret=client_secret, auth=auth, registered=True)


def authorization_url(
    discovery: Discovery,
    client: Client,
    *,
    scopes: tuple[str, ...],
    redirect_uri: str,
    state: str,
    verifier: str,
) -> str:
    query = {
        "response_type": "code",
        "client_id": client.client_id,
        "redirect_uri": redirect_uri,
        "state": state,
        "code_challenge": code_challenge(verifier),
        "code_challenge_method": "S256",
        "resource": discovery.resource,
    }
    if scopes:
        query["scope"] = " ".join(scopes)
    if _same_issuer(discovery.issuer, GOOGLE_ISSUER):
        # Google knows no offline_access scope: it gives a refresh token for access_type=offline.
        query["access_type"] = "offline"
        query["prompt"] = "consent"
    joiner = "&" if "?" in discovery.authorization_endpoint else "?"
    return discovery.authorization_endpoint + joiner + urlencode(query, quote_via=quote)


def _proof(client: Client, form: dict[str, str]) -> dict[str, str]:
    """The client's proof at the token endpoint: its id in the form, its secret in a Basic
    header or the form."""
    if client.auth == "client_secret_basic":
        pair = f"{quote(client.client_id, safe='')}:{quote(client.client_secret or '', safe='')}"
        return {"authorization": "Basic " + base64.b64encode(pair.encode()).decode()}
    form["client_id"] = client.client_id
    if client.auth == "client_secret_post":
        form["client_secret"] = client.client_secret or ""
    return {}


def _said(answer: dict[str, Any] | None) -> str:
    if answer is None:
        return ""
    for key in ("error_description", "error"):
        value: Any = answer.get(key)
        if isinstance(value, str) and value.strip():
            return one_line(value, 200)
    return ""


@dataclass(frozen=True)
class Redeemed:
    refresh_token: str
    # The scopes the server says it granted; None: it didn't say, so the ones asked for
    # (RFC 6749, section 5.1).
    granted: tuple[str, ...] | None


def _granted(answer: dict[str, Any]) -> tuple[str, ...] | None:
    said: Any = answer.get("scope")
    if not isinstance(said, str):
        return None
    # Separated by spaces, as OAuth has it, or by commas, as Slack does.
    found = [s for s in said.replace(",", " ").split() if _is_scope(s)]
    return tuple(dict.fromkeys(found))[:MAX_SCOPES]


async def redeem(
    http: httpx.AsyncClient,
    grant: Grant,
    *,
    code: str,
    verifier: str,
) -> Redeemed:
    """Trades the authorization code for a refresh token (the access token is dropped)."""
    form = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": grant.redirect_uri,
        "code_verifier": verifier,
        "resource": grant.resource,
    }
    headers = {"content-type": "application/x-www-form-urlencoded", **_proof(grant.client, form)}
    status, answer = await _send(
        http, "POST", grant.token_endpoint, headers=headers, content=urlencode(form)
    )
    host = _host(grant.issuer)
    if status != 200:
        why = _said(answer)
        raise OAuthProblem(
            f"{host} refused to hand over the sign-in ({status}{': ' + why if why else ''})."
        )
    answer = answer or {}
    refresh_token: Any = answer.get("refresh_token")
    if refresh_token is None:
        raise OAuthProblem(
            f"{host} gave no refresh token, so qbot couldn't stay signed in. The server may need "
            "the offline_access scope allowed for this client."
        )
    if not _keepable(refresh_token):
        raise OAuthProblem(f"{host} gave a refresh token qbot couldn't keep in the Keychain.")
    return Redeemed(refresh_token=refresh_token, granted=_granted(answer))


@dataclass(frozen=True)
class Access:
    token: str
    expires_in: float
    rotated: str | None


EXPIRED = (
    "The connection's sign-in expired: its authorization server refused qbot's refresh token. "
    "Press Connect to sign in again."
)


async def refresh(http: httpx.AsyncClient, grant: Grant, refresh_token: str) -> Access:
    """An access token for the resource, from the refresh token. `rotated`: a new refresh token
    the server handed back in its place."""
    form = {
        "grant_type": "refresh_token",
        "refresh_token": refresh_token,
        "resource": grant.resource,
    }
    headers = {"content-type": "application/x-www-form-urlencoded", **_proof(grant.client, form)}
    status, answer = await _send(
        http, "POST", grant.token_endpoint, headers=headers, content=urlencode(form)
    )
    if status in (400, 401):
        raise SignInExpired(EXPIRED)
    if status != 200 or answer is None:
        raise OAuthProblem(
            f"The connection's authorization server answered {status} to qbot's refresh."
        )
    token: Any = answer.get("access_token")
    kind: Any = answer.get("token_type")
    if not _keepable(token) or (kind is not None and str(kind).lower() != "bearer"):
        raise OAuthProblem(
            "The connection's authorization server gave no bearer access token qbot could use."
        )
    expires: Any = answer.get("expires_in")
    lifetime = float(expires) if isinstance(expires, int | float) and expires > 0 else 300.0
    rotated: Any = answer.get("refresh_token")
    return Access(
        token=token,
        expires_in=lifetime,
        rotated=rotated if _keepable(rotated) and rotated != refresh_token else None,
    )
