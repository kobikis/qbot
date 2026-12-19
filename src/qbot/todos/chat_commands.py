"""`todo <text> [day words]` and `todos`, the same on every Surface (ported from software-factory
#263, #270). Replies are plain text: a to-do's words may come from mail through qbot. Slack and
Telegram add their own Done / Tomorrow / Next week buttons to `todos`, from `store.listing`."""

from qbot.chat_commands import ChatCommandContext, ChatCommandRefused, ChatReply
from qbot.todos import store
from qbot.todos.store import TodoRefused, TodoView
from qbot.todos.words import is_todo_list, todo_words

# How many open to-dos `todos` lists; the rest are on the To-dos page.
LISTED = 20
NONE_OPEN = 'No open to-dos. Send "todo" and what to do to add one.'
PAGE = "/todos"


def added_words(todo: TodoView) -> str:
    return f"Added to-do #{todo.number}: {todo.text}" + (
        "" if todo.due is None else f" (due {todo.due})"
    )


def todo_line(todo: TodoView) -> str:
    return f"#{todo.number} {todo.text}" + ("" if todo.dueText is None else f" ({todo.dueText})")


def list_words(open_: list[TodoView]) -> str:
    """`todos`: the open ones (not snoozed past today), overdue first."""
    if not open_:
        return NONE_OPEN
    more = len(open_) - LISTED
    lines = [f"To-dos ({len(open_)} open):", *(todo_line(todo) for todo in open_[:LISTED])]
    if more > 0:
        lines.append(f"…and {more} more on the To-dos page.")
    return "\n".join(lines)


def _todos(ctx: ChatCommandContext, text: str) -> ChatReply | None:
    if is_todo_list(text):
        return ChatReply(text=list_words(store.listing(ctx.db, ctx.clock()).open), open=PAGE)
    said = todo_words(text)
    if said is None:
        return None
    try:
        todo = store.add(ctx.db, ctx.clock(), said.text, said.due, ctx.surface)
    except TodoRefused as refused:
        raise ChatCommandRefused(f"Couldn't add that to-do: {refused}") from None
    return ChatReply(text=added_words(todo), open=PAGE)


commands = [_todos]
