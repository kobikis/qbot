"""The Owner's message as the answer to a waiting Question: the one rule for every Surface.

A message sent in a Conversation whose Task waits on a Question answers it, instead of queueing
behind the Task. The Surface decides which Conversation a message is in, and has already taken out
chat commands and messages with files. The oldest waiting Question is answered first."""

from dataclasses import dataclass

from qbot.db import Database
from qbot.deps import Clock, timestamp
from qbot.inbox import store as inbox
from qbot.inbox.store import ProposalView
from qbot.tasks.service import TaskService


@dataclass(frozen=True)
class Answered:
    question: ProposalView
    task_id: str


async def answer_message(
    database: Database,
    tasks: TaskService,
    clock: Clock,
    conversation_id: str | None,
    text: str,
    *,
    question_id: str | None = None,
) -> Answered | None:
    """Answers the Question waiting in the Conversation (`question_id` first, if that one waits)
    with `text`, and lets its Task go on. None, changing nothing, when none waits. Raises
    `inbox.DecisionRefused`, in the Owner's words, when the text can't be an answer (too long)."""
    if conversation_id is None:
        return None
    async with database.transaction() as db:
        waiting = inbox.waiting_questions(db, conversation_id)
        if not waiting:
            return None
        chosen = question_id if question_id in waiting else waiting[0]
        view = inbox.decide(db, chosen, approve=True, now=timestamp(clock()), text=text)
    if view.taskId is None:
        return None
    await tasks.after_decision(view.taskId)
    return Answered(question=view, task_id=view.taskId)
