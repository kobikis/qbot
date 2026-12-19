"""The web chat's commands: each message comes here first, and becomes a Task only when no
command takes it (`reply` is null)."""

from typing import Annotated

from fastapi import APIRouter
from pydantic import BaseModel, Field

from qbot.commands import CommandContext, run_command
from qbot.deps import ClockDep, DbDep, writing

router = APIRouter(prefix="/commands")


class Said(BaseModel):
    text: Annotated[str, Field(max_length=20_000)]


class See(BaseModel):
    label: str
    path: str


class Reply(BaseModel):
    reply: str | None
    see: See | None = None


@router.post("")
def say(body: Said, db: DbDep, clock: ClockDep) -> Reply:
    with writing(db):
        reply = run_command(CommandContext(db=db, now=clock(), surface="web"), body.text)
    if reply is None:
        return Reply(reply=None)
    see = None if reply.see is None else See(label=reply.see.label, path=reply.see.path)
    return Reply(reply=reply.text, see=see)
