"""Web chat's Record button (the Owner's session only): `POST /api/hearing` with one recording, as
base64, answers its words, `{"text": …}`, for the Owner to look over in the question box and send
themselves. Nothing is kept and no Task starts. 422 with why, when it can't be heard."""

import base64
import binascii
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from qbot.hearing.hearing import MAX_FILE, TOO_LARGE, UNREADABLE, CantHear, Ears

router = APIRouter(prefix="/hearing")


def _ears(request: Request) -> Ears:
    return request.app.state.hearing


class Recording(BaseModel):
    data: str = Field(repr=False)


class Words(BaseModel):
    text: str


@router.post("")
async def hear(recording: Recording, ears: Annotated[Ears, Depends(_ears)]) -> Words:
    if len(recording.data) > MAX_FILE * 4 // 3 + 4:
        raise HTTPException(413, TOO_LARGE)
    try:
        heard = await ears.hear(base64.b64decode(recording.data, validate=True))
    except binascii.Error:
        raise HTTPException(422, UNREADABLE) from None
    except CantHear as why:
        raise HTTPException(422, str(why)) from None
    return Words(text=heard.text)
