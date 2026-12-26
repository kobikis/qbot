"""Settings → Connections' API for MCP connections (the Owner's session only; `qbot.mcp.service`).

- `GET /api/mcp` → `{connections, official, redirectUri}`; `POST /api/mcp` adds one (201).
- `DELETE /api/mcp/{name}`: removes it and deletes its secrets from the Keychain.
- `POST /api/mcp/{name}/check`: lists its tools again.
- `GET /api/mcp/{name}/sign-in` → `{readOnly, full}`: the scopes each choice asks for (OAuth);
  `POST /api/mcp/{name}/sign-in {access}` → `{url}`: where the browser consents to one;
  `POST /api/mcp/sign-in/finish`: the code the authorization server sent back to the UI.
- `PUT /api/mcp/{name}/secret {token}` (header token) or `{clientId, clientSecret}` (OAuth
  client): a connection's secret pasted on its card, as an imported one (qbot#22) needs.
- `PUT /api/mcp/{name}/may-receive-reads {allowed}`, `POST /api/mcp/{name}/allow-reads`.
- `PUT /api/mcp/{name}/tools/{tool}/switch {switch, seen, confirmed}` (an action goes On only
  `confirmed`, after the Owner saw its `onWarning`; else 409 with the warning),
  `PUT …/kind {kind}`, `POST …/review {seen}`.

Secrets come in once and never go back out: a view holds no token.
"""

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from qbot.mcp.definitions import Kind, Switch
from qbot.mcp.official import OFFICIAL_SERVERS, OfficialServer
from qbot.mcp.refused import McpRefused
from qbot.mcp.scopes import Access
from qbot.mcp.service import ConnectionView, McpConnections, SignInChoice
from qbot.mcp.sign_in import SignInFinished

router = APIRouter(prefix="/mcp")


def _mcp(request: Request) -> McpConnections:
    return request.app.state.mcp


McpDep = Annotated[McpConnections, Depends(_mcp)]


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class McpPage(BaseModel):
    connections: list[ConnectionView]
    official: list[OfficialServer]
    # The redirect URI to register with an authorization server that needs one.
    redirectUri: str


class AddConnection(_Body):
    name: Annotated[str, Field(max_length=100)]
    url: Annotated[str, Field(max_length=2000)]
    signIn: Literal["none", "header-token", "oauth"]
    header: Annotated[str | None, Field(max_length=100)] = None
    token: Annotated[str | None, Field(max_length=10_000)] = None
    clientId: Annotated[str | None, Field(max_length=2000)] = None
    clientSecret: Annotated[str | None, Field(max_length=2000)] = None


class PasteSecret(_Body):
    token: Annotated[str | None, Field(max_length=10_000)] = None
    clientId: Annotated[str | None, Field(max_length=2000)] = None
    clientSecret: Annotated[str | None, Field(max_length=2000)] = None


class StartSignIn(_Body):
    access: Access


class SignInStarted(BaseModel):
    url: str


class FinishSignIn(_Body):
    state: Annotated[str, Field(max_length=200)]
    code: Annotated[str | None, Field(max_length=4000)] = None
    error: Annotated[str | None, Field(max_length=200)] = None
    errorDescription: Annotated[str | None, Field(max_length=1000)] = None
    iss: Annotated[str | None, Field(max_length=2000)] = None


class MayReceiveReads(_Body):
    allowed: bool


class PublicAnswers(_Body):
    public: bool


class SetSwitch(_Body):
    switch: Switch
    seen: Annotated[str, Field(max_length=64)]
    confirmed: bool = False


class SetKind(_Body):
    kind: Kind | None


class Review(_Body):
    seen: Annotated[str, Field(max_length=64)]


def _refused(refused: McpRefused) -> HTTPException:
    return HTTPException(status_code=refused.status, detail=refused.words)


@router.get("")
async def page(mcp: McpDep) -> McpPage:
    return McpPage(
        connections=await mcp.views(), official=OFFICIAL_SERVERS, redirectUri=mcp.redirect_uri
    )


@router.post("", status_code=201)
async def add(body: AddConnection, mcp: McpDep) -> ConnectionView:
    try:
        return await mcp.add(
            name=body.name.strip(),
            url=body.url.strip(),
            sign_in=body.signIn,
            header=(body.header or "").strip() or None,
            token=(body.token or "").strip() or None,
            client_id=(body.clientId or "").strip() or None,
            client_secret=(body.clientSecret or "").strip() or None,
        )
    except McpRefused as refused:
        raise _refused(refused) from None


@router.delete("/{name}", status_code=204)
async def remove(name: str, mcp: McpDep) -> Response:
    try:
        await mcp.remove(name)
    except McpRefused as refused:
        raise _refused(refused) from None
    return Response(status_code=204)


@router.post("/{name}/check")
async def check(name: str, mcp: McpDep) -> ConnectionView:
    try:
        return await mcp.check(name)
    except McpRefused as refused:
        raise _refused(refused) from None


@router.post("/sign-in/finish")
async def finish_sign_in(body: FinishSignIn, mcp: McpDep) -> SignInFinished:
    return await mcp.finish_sign_in(
        state=body.state,
        code=body.code,
        error=body.error,
        error_description=body.errorDescription,
        issuer=body.iss,
    )


@router.get("/{name}/sign-in")
async def sign_in_choice(name: str, mcp: McpDep) -> SignInChoice:
    try:
        offered = await mcp.sign_in_choice(name)
    except McpRefused as refused:
        raise _refused(refused) from None
    return SignInChoice(
        readOnly=None if offered.read_only is None else list(offered.read_only),
        full=list(offered.full),
    )


@router.post("/{name}/sign-in")
async def start_sign_in(name: str, body: StartSignIn, mcp: McpDep) -> SignInStarted:
    try:
        return SignInStarted(url=await mcp.start_sign_in(name, body.access))
    except McpRefused as refused:
        raise _refused(refused) from None


@router.put("/{name}/secret")
async def paste_secret(name: str, body: PasteSecret, mcp: McpDep) -> ConnectionView:
    try:
        return await mcp.set_secret(
            name,
            token=(body.token or "").strip() or None,
            client_id=(body.clientId or "").strip() or None,
            client_secret=(body.clientSecret or "").strip() or None,
        )
    except McpRefused as refused:
        raise _refused(refused) from None


@router.put("/{name}/public-answers")
async def public_answers(name: str, body: PublicAnswers, mcp: McpDep) -> ConnectionView:
    try:
        return await mcp.set_public_answers(name, body.public)
    except McpRefused as refused:
        raise _refused(refused) from None


@router.put("/{name}/may-receive-reads")
async def may_receive_reads(name: str, body: MayReceiveReads, mcp: McpDep) -> ConnectionView:
    try:
        return await mcp.set_may_receive_reads(name, body.allowed)
    except McpRefused as refused:
        raise _refused(refused) from None


@router.post("/{name}/allow-reads")
async def allow_reads(name: str, mcp: McpDep) -> ConnectionView:
    try:
        return await mcp.allow_reads(name)
    except McpRefused as refused:
        raise _refused(refused) from None


@router.put("/{name}/tools/{tool}/switch")
async def set_switch(name: str, tool: str, body: SetSwitch, mcp: McpDep) -> ConnectionView:
    try:
        return await mcp.set_switch(
            name, tool, body.switch, seen=body.seen, confirmed=body.confirmed
        )
    except McpRefused as refused:
        raise _refused(refused) from None


@router.put("/{name}/tools/{tool}/kind")
async def set_kind(name: str, tool: str, body: SetKind, mcp: McpDep) -> ConnectionView:
    try:
        return await mcp.set_kind(name, tool, body.kind)
    except McpRefused as refused:
        raise _refused(refused) from None


@router.post("/{name}/tools/{tool}/review")
async def review(name: str, tool: str, body: Review, mcp: McpDep) -> ConnectionView:
    try:
        return await mcp.review(name, tool, seen=body.seen)
    except McpRefused as refused:
        raise _refused(refused) from None
