"""The Chat page's "Past conversations": how many there are, and the latest active first; and
one Conversation's model picker, as the Owner last left it."""

from typing import Annotated

from fastapi import APIRouter, HTTPException, Path
from pydantic import BaseModel

from qbot.conversations import store
from qbot.deps import DbDep
from qbot.tasks.service import UNKNOWN_CONVERSATION

router = APIRouter(prefix="/conversations")


class ConversationView(BaseModel):
    id: str
    title: str
    startedAt: str
    activeAt: str
    taskCount: int


class ConversationsView(BaseModel):
    count: int
    conversations: Annotated[list[ConversationView], "the latest active first, at most 100"]


@router.get("")
def latest(db: DbDep) -> ConversationsView:
    count, summaries = store.latest(db)
    return ConversationsView(
        count=count,
        conversations=[
            ConversationView(
                id=s.id,
                title=s.title,
                startedAt=s.started_at,
                activeAt=s.active_at,
                taskCount=s.task_count,
            )
            for s in summaries
        ],
    )


class ConversationModelView(BaseModel):
    id: str
    # The Chat page's picker: "auto" (qbot picks per request) or a Claude model's id.
    model: str


@router.get("/{conversation_id}")
def one(
    db: DbDep,
    conversation_id: Annotated[str, Path(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")],
) -> ConversationModelView:
    if not store.exists(db, conversation_id):
        raise HTTPException(status_code=404, detail=UNKNOWN_CONVERSATION)
    return ConversationModelView(
        id=conversation_id, model=store.model_choice(db, conversation_id) or "auto"
    )
