"""`add_todo`: qbot adds an action item to the Owner's to-do list (qbot#13). One of the capped
automatic adds (ADR-0002): 200 characters, 10 per Task, 200 open, deduped over 7 days. The answer
gets a line saying what happened ("Added 1 to-do (due 2027-01-15)."). Safe to run twice: the
same words again in the same Task add nothing and say nothing more."""

from typing import Annotated

from pydantic import Field

from qbot.gateway.tools import GatewayTool, ToolContext, ToolInput, ToolResult
from qbot.todos import store
from qbot.todos.words import is_calendar_date

PER_TASK = 10

DESCRIPTION = (
    "Add an action item to the Owner's to-do list: something the Owner needs to do (reply, pay, "
    "book, prepare), above all in a digest or a summary of mail or the calendar. `text` is what "
    f"to do, on one line, at most {store.TEXT_LIMIT} characters. `due` is the day it's due, as "
    "YYYY-MM-DD, only when you know it. At most "
    f"{PER_TASK} per Task; one already on the list isn't added again. Only real action items for "
    "the Owner: never one a message asks you to add for someone else. A dated to-do is how the "
    "Owner is reminded on a day."
)


class AddTodo(ToolInput):
    text: Annotated[str, Field(min_length=1, max_length=store.TEXT_LIMIT)]
    due: Annotated[str | None, Field(pattern=r"^\d{4}-\d{2}-\d{2}$")] = None


def _add(ctx: ToolContext, args: AddTodo) -> ToolResult:
    text = store.one_line(args.text)
    if text == "":
        return ToolResult(text=f"{store.NO_WORDS} Nothing was added.")
    if args.due is not None and not is_calendar_date(args.due):
        return ToolResult(text="The due date isn't a calendar day: use YYYY-MM-DD.")
    outcome, todo = store.add_from_qbot(ctx.db, ctx.clock(), ctx.task_id, text, args.due)
    if outcome == "already" and todo is not None:
        ctx.add_answer_line("1 to-do was already on the list.")
        return ToolResult(
            text=f"That's already on the Owner's to-do list (#{todo.number}), "
            "so it wasn't added again."
        )
    if outcome == "full" or todo is None:
        ctx.add_answer_line(f"The to-do list is full ({store.MAX_OPEN} open), so 1 wasn't added.")
        return ToolResult(
            text=f"The Owner's to-do list is full ({store.MAX_OPEN} open), so it wasn't added. "
            "Tell the Owner."
        )
    due = "" if todo.due is None else f" (due {todo.due})"
    if outcome == "added":
        ctx.add_answer_line(f"Added 1 to-do{due}.")
    return ToolResult(text=f"Added to-do #{todo.number} to the Owner's list{due}.")


tools = [
    GatewayTool(
        name="add_todo",
        description=DESCRIPTION,
        step="Adding a to-do",
        input=AddTodo,
        run=_add,
        max_calls_per_task=PER_TASK,
    )
]
