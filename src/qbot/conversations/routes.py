"""The Chat page's "Past conversations": how many there are, and the latest active first."""

from typing import Annotated

from fastapi import APIRouter
from pydantic import BaseModel

from qbot.conversations import store
from qbot.deps import DbDep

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
