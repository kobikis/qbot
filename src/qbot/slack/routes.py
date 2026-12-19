"""Settings → Slack's API: set up qbot's own Slack app and claim it (the Owner's session only).

- `GET /api/slack`: how it is connected, the manifest to paste, the Owner's member id and any
  open claim. No token is ever sent back.
- `PUT /api/slack/tokens {botToken, appToken}`: checks both with Slack, keeps them in the
  Keychain (`slack-bot-token`, `slack-app-token`, listed in Settings → Secrets) and connects.
  400 `{bot?, app?}` with why each won't do.
- `DELETE /api/slack/tokens`: forgets them and disconnects.
- `POST /api/slack/claim`: a one-time code (shown once, 10 minutes) for the Owner to DM the bot
  as `claim <code>`. `DELETE /api/slack/owner`: forgets the Owner; Slack answers no one.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from qbot.db import Database
from qbot.deps import timestamp
from qbot.slack.connection import manifest_json, new_app_url
from qbot.slack.service import SlackService, State
from qbot.surfaces import owners

router = APIRouter(prefix="/slack")


def _slack(request: Request) -> SlackService:
    return request.app.state.slack


def _database(request: Request) -> Database:
    return request.app.state.database


SlackDep = Annotated[SlackService, Depends(_slack)]
DatabaseDep = Annotated[Database, Depends(_database)]


class SlackView(BaseModel):
    state: State
    problem: str | None
    workspace: str | None
    bot: str | None
    owner: str | None
    claimExpiresAt: str | None
    claimRefusal: str | None
    manifest: str
    newAppUrl: str


class Tokens(BaseModel):
    botToken: str
    appToken: str


class Claim(BaseModel):
    code: str
    expiresAt: str


def _view(slack: SlackService, database: Database) -> SlackView:
    with database.read() as db:
        owner = owners.owner(db, "slack")
    expires = slack.claims.pending()
    return SlackView(
        state=slack.state,
        problem=slack.problem,
        workspace=slack.workspace,
        bot=slack.bot,
        owner=owner,
        claimExpiresAt=None if expires is None else timestamp(expires),
        claimRefusal=None if slack.surface is None else slack.surface.claim_refusal,
        manifest=manifest_json(),
        newAppUrl=new_app_url(),
    )


@router.get("")
async def slack_view(slack: SlackDep, database: DatabaseDep) -> SlackView:
    return _view(slack, database)


@router.put("/tokens", response_model=SlackView)
async def connect(body: Tokens, slack: SlackDep, database: DatabaseDep) -> SlackView | JSONResponse:
    check = await slack.connect(body.botToken, body.appToken)
    if not check.ok:
        detail = {
            key: words
            for key, words in (("bot", check.bot_problem), ("app", check.app_problem))
            if words is not None
        }
        return JSONResponse({"detail": detail}, status_code=400)
    return _view(slack, database)


@router.delete("/tokens")
async def disconnect(slack: SlackDep, database: DatabaseDep) -> SlackView:
    await slack.disconnect()
    return _view(slack, database)


@router.post("/claim")
async def start_claim(slack: SlackDep) -> Claim:
    if slack.surface is None:
        raise HTTPException(status_code=409, detail="Connect qbot's Slack app first.")
    slack.surface.claim_refusal = None
    code, expires = slack.claims.start()
    return Claim(code=code, expiresAt=timestamp(expires))


@router.delete("/owner")
async def forget_owner(slack: SlackDep, database: DatabaseDep) -> SlackView:
    slack.claims.cancel()
    async with database.transaction() as db:
        owners.clear_owner(db, "slack")
    return _view(slack, database)
