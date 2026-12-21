"""The Inbox's API: list the Proposals, read one, approve or reject one (the Owner's session
only). Approving takes which button was pressed and, for a kind with an editable field, the
Owner's text for it (`qbot.gateway.tools.Editable`)."""

from typing import Annotated

from fastapi import APIRouter, Body, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from qbot.db import Database
from qbot.deps import ClockDep, timestamp
from qbot.gateway.tools import Choice, ToolRegistry
from qbot.inbox import store
from qbot.inbox.store import ProposalView
from qbot.tasks.service import TaskService

# Far past any editable field's own cap, which the tool's strict input enforces.
MAX_EDIT_CHARS = 200_000

router = APIRouter(prefix="/inbox")


class InboxView(BaseModel):
    proposals: list[ProposalView]


class Approval(BaseModel):
    """How the Owner approves: the button (`second`: the kind's second one) and the text they
    left in its editable field (None: as the agent wrote it)."""

    model_config = ConfigDict(extra="forbid")

    choice: Choice = "approve"
    text: Annotated[str, Field(max_length=MAX_EDIT_CHARS)] | None = None


def _database(request: Request) -> Database:
    return request.app.state.database


def _tasks(request: Request) -> TaskService:
    return request.app.state.tasks


def _tools(request: Request) -> ToolRegistry:
    return request.app.state.gateway.tools


DatabaseDep = Annotated[Database, Depends(_database)]
TasksDep = Annotated[TaskService, Depends(_tasks)]
ToolsDep = Annotated[ToolRegistry, Depends(_tools)]


@router.get("")
def inbox(database: DatabaseDep) -> InboxView:
    with database.connect() as db:
        return InboxView(proposals=store.listing(db))


@router.get("/{proposal_id}")
def proposal(proposal_id: str, database: DatabaseDep) -> ProposalView:
    """One Proposal, waiting or decided: the web Inbox's page for it (`store.inbox_path`)."""
    with database.connect() as db:
        found = store.get(db, proposal_id)
    if found is None:
        raise HTTPException(status_code=404, detail=store.NO_SUCH_PROPOSAL)
    return found


async def _decide(
    proposal_id: str,
    *,
    approve: bool,
    database: Database,
    tasks: TaskService,
    now: str,
    approval: Approval | None = None,
    tools: ToolRegistry | None = None,
) -> ProposalView:
    # The decision is committed before the Task resumes.
    how = approval or Approval()
    try:
        async with database.transaction() as db:
            view = store.decide(
                db,
                proposal_id,
                approve=approve,
                now=now,
                choice=how.choice,
                text=how.text,
                tools=tools,
            )
    except LookupError:
        raise HTTPException(status_code=404, detail=store.NO_SUCH_PROPOSAL) from None
    except store.AlreadyDecided as decided:
        raise HTTPException(status_code=409, detail=str(decided)) from None
    except store.DecisionRefused as refused:
        raise HTTPException(status_code=422, detail=str(refused)) from None
    if view.taskId is not None:
        await tasks.after_decision(view.taskId)
    return view


@router.post("/{proposal_id}/approve")
async def approve(
    proposal_id: str,
    database: DatabaseDep,
    tasks: TasksDep,
    tools: ToolsDep,
    clock: ClockDep,
    approval: Annotated[Approval | None, Body()] = None,
) -> ProposalView:
    return await _decide(
        proposal_id,
        approve=True,
        database=database,
        tasks=tasks,
        now=timestamp(clock()),
        approval=approval,
        tools=tools,
    )


@router.post("/{proposal_id}/reject")
async def reject(
    proposal_id: str, database: DatabaseDep, tasks: TasksDep, clock: ClockDep
) -> ProposalView:
    return await _decide(
        proposal_id, approve=False, database=database, tasks=tasks, now=timestamp(clock())
    )
