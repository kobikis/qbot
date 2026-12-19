"""The Inbox's API: list the Proposals, approve or reject one (the Owner's session only)."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from qbot.db import Database
from qbot.deps import ClockDep, timestamp
from qbot.inbox import store
from qbot.inbox.store import ProposalView
from qbot.tasks.service import TaskService

router = APIRouter(prefix="/inbox")


class InboxView(BaseModel):
    proposals: list[ProposalView]


def _database(request: Request) -> Database:
    return request.app.state.database


def _tasks(request: Request) -> TaskService:
    return request.app.state.tasks


DatabaseDep = Annotated[Database, Depends(_database)]
TasksDep = Annotated[TaskService, Depends(_tasks)]


@router.get("")
def inbox(database: DatabaseDep) -> InboxView:
    with database.connect() as db:
        return InboxView(proposals=store.listing(db))


async def _decide(
    proposal_id: str, *, approve: bool, database: Database, tasks: TaskService, now: str
) -> ProposalView:
    # The decision is committed before the Task resumes.
    try:
        async with database.transaction() as db:
            view = store.decide(db, proposal_id, approve=approve, now=now)
    except LookupError:
        raise HTTPException(status_code=404, detail=store.NO_SUCH_PROPOSAL) from None
    except store.AlreadyDecided as decided:
        raise HTTPException(status_code=409, detail=str(decided)) from None
    if view.taskId is not None:
        await tasks.after_decision(view.taskId)
    return view


@router.post("/{proposal_id}/approve")
async def approve(
    proposal_id: str, database: DatabaseDep, tasks: TasksDep, clock: ClockDep
) -> ProposalView:
    return await _decide(
        proposal_id, approve=True, database=database, tasks=tasks, now=timestamp(clock())
    )


@router.post("/{proposal_id}/reject")
async def reject(
    proposal_id: str, database: DatabaseDep, tasks: TasksDep, clock: ClockDep
) -> ProposalView:
    return await _decide(
        proposal_id, approve=False, database=database, tasks=tasks, now=timestamp(clock())
    )
