"""`GET /api/agent`: the agent is up, restarting, or down saying why, and how many Tasks wait."""

from fastapi import APIRouter, Request

from qbot.tasks.agent_queue import AgentStatus
from qbot.tasks.service import TaskService

router = APIRouter(prefix="/agent")


@router.get("")
def agent_status(request: Request) -> AgentStatus:
    tasks: TaskService = request.app.state.tasks
    return tasks.agent_status()
