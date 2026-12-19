"""Settings → Telegram's API: connect a bot token, disconnect, and make a pairing code. The token
comes in here only: never into a log line, an answer or the database (the Keychain keeps it)."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from qbot.telegram.service import Pairing, TelegramRefused, TelegramService, TelegramView

router = APIRouter(prefix="/telegram")


def _telegram(request: Request) -> TelegramService:
    return request.app.state.telegram


TelegramDep = Annotated[TelegramService, Depends(_telegram)]


class Connect(BaseModel):
    token: Annotated[str, Field(max_length=200, repr=False)]


@router.get("")
async def telegram(service: TelegramDep) -> TelegramView:
    return service.view()


@router.put("")
async def connect(body: Connect, service: TelegramDep) -> TelegramView:
    """Checks the token with Telegram (`getMe`), starts the bot on it, and keeps it."""
    try:
        return await service.connect(body.token)
    except TelegramRefused as refused:
        raise HTTPException(status_code=400, detail=str(refused)) from None


@router.delete("")
async def disconnect(service: TelegramDep) -> TelegramView:
    return await service.disconnect()


@router.post("/pairing")
async def pairing(service: TelegramDep) -> Pairing:
    """A one-time code: the Owner sends `/pair <code>` to the bot within 10 minutes, once."""
    try:
        return await service.start_pairing()
    except TelegramRefused as refused:
        raise HTTPException(status_code=409, detail=str(refused)) from None
