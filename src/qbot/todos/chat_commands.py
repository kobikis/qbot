"""`todo <text> [day words]` and `todos`, the same on every Surface (ported from software-factory
#263, #270). Slack and Telegram add their own Done / Tomorrow / Next week buttons to `todos`, from
`store.listing`."""

from qbot.commands import CommandContext, CommandReply, SeeAlso
from qbot.todos import store
from qbot.todos.store import TodoRefused, TodoView
from qbot.todos.words import is_todo_list, todo_words

# How many open to-dos `todos` lists; the rest are on the To-dos page.
LISTED = 20
NONE_OPEN = 'No open to-dos. Send "todo" and what to do to add one.'
TODOS_PAGE = SeeAlso(label="To-dos", path="/todos")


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


def todo_command(context: CommandContext, text: str) -> CommandReply | None:
    if is_todo_list(text):
        return CommandReply(list_words(store.listing(context.db, context.now).open), TODOS_PAGE)
    said = todo_words(text)
    if said is None:
        return None
    try:
        todo = store.add(context.db, context.now, said.text, said.due, context.surface)
    except TodoRefused as refused:
        return CommandReply(f"Couldn't add that to-do: {refused}")
    return CommandReply(added_words(todo), TODOS_PAGE)


commands = [todo_command]
