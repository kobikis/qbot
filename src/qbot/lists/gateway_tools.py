"""The agent's List tools (qbot#10, ADR-0002). It reads Lists with `search_notes`, as Notes.

- `add_list_items` is one of the capped automatic adds: it adds items and entries straight to a
  List (making it if there is none), tagged `by="agent"` with the Task, and never changes a value.
  20 items a call, 5 calls a Task, and every List limit. A line under the answer says what it did.
  Safe to run twice: what this same Task added before isn't added or said again.
- `change_list_value` is a Proposal: the Owner sees "Change bub from 1234 to 0521112233 in
  phones?" in the Inbox, and only their Approve changes it.

The agent never ticks, removes or deletes: there is no tool for it. Both tools hand the model
words from a List, so they are private reads (ADR-0004), and a List holding items the agent added
marks the Task as having read external content (`qbot.tasks.external_reads`).
"""

from typing import Annotated

from pydantic import Field

from qbot.gateway.tools import (
    GatewayTool,
    NotProposable,
    ProposalKind,
    ProposalText,
    ToolContext,
    ToolInput,
    ToolResult,
)
from qbot.lists import store
from qbot.lists.items import (
    EXTERNAL_LIST,
    ITEM_MAX,
    KEY_MAX,
    NAME_MAX,
    Entry,
    EntryItem,
    ItemInput,
    ListRefused,
    Plain,
    list_words,
    name_problem,
)
from qbot.notes.store import Note
from qbot.tasks import external_reads

ITEMS_PER_CALL = 20
CALLS_PER_TASK = 5

ADD_DESCRIPTION = (
    "Add items to one of the Owner's lists (groceries, packing, gift ideas, phone numbers), when "
    "the Owner asks. A list that doesn't exist yet is made. Each item is plain `text`, or an "
    "entry: a `key` (such as a name) with its value as `text`. At most "
    f"{ITEMS_PER_CALL} items a call and {CALLS_PER_TASK} calls a Task; a list's name and a key "
    f"at most {NAME_MAX} characters, an item at most {ITEM_MAX}, on one line. You can only add: "
    "never tick, remove or delete. An entry whose key is there already with another value isn't "
    "changed: to change it, call change_list_value, which asks the Owner. Find what's on a list "
    "with search_notes."
)
CHANGE_DESCRIPTION = (
    "Ask the Owner to change the value of an entry already on one of their lists (a phone "
    "number, say). The Owner approves or rejects it in the Inbox; nothing changes until they "
    "approve."
)

type Name = Annotated[str, Field(min_length=1, max_length=NAME_MAX)]
type Key = Annotated[str, Field(min_length=1, max_length=KEY_MAX)]
type Text = Annotated[str, Field(min_length=1, max_length=ITEM_MAX)]


class ListItemArg(ToolInput):
    text: Text
    key: Key | None = None


class AddListItems(ToolInput):
    list: Name
    items: Annotated[list[ListItemArg], Field(min_length=1, max_length=ITEMS_PER_CALL)]


class ChangeListValue(ToolInput):
    list: Name
    key: Key
    value: Text


def _one_line(text: str) -> str:
    return " ".join(text.split())


def _mark_if_external(ctx: ToolContext, found: Note | None) -> None:
    """A List holding the agent's items may carry words from mail or a web page."""
    if found is not None and any(item.by == "agent" for item in found.items or ()):
        external_reads.mark(ctx.db, ctx.task_id, EXTERNAL_LIST, ctx.clock())


def _inputs(args: AddListItems) -> list[ItemInput] | str:
    inputs: list[ItemInput] = []
    for item in args.items:
        text = _one_line(item.text)
        key = None if item.key is None else _one_line(item.key)
        if not text or key == "":
            return "An item can't be empty. Nothing was added."
        inputs.append(Plain(text) if key is None else Entry(key, text))
    return inputs


def _add(ctx: ToolContext, args: AddListItems) -> ToolResult:
    name = _one_line(args.list)
    inputs = _inputs(args)
    if isinstance(inputs, str):
        return ToolResult(text=inputs)
    try:
        addition, saved = store.add(
            ctx.db, ctx.clock(), name, inputs, change_values=False, by="agent", task_id=ctx.task_id
        )
    except ListRefused as refused:
        ctx.add_answer_line(f"Couldn't add to {name}: {refused.words}")
        return ToolResult(text=f"Nothing was added to {name}: {refused.words} Tell the Owner.")
    _mark_if_external(ctx, saved)
    title = saved.title
    new = [*addition.added, *addition.added_keys]
    there = [*addition.already, *addition.same]
    if new:
        ctx.add_answer_line(f"Added {len(new)} {'item' if len(new) == 1 else 'items'} to {title}.")
    elif there and not addition.added_before:
        ctx.add_answer_line(f"{title} had {'that' if len(there) == 1 else 'those'} already.")
    parts: list[str] = []
    done = [*new, *addition.added_before]
    if done:
        parts.append(f"Added to {title}: {', '.join(done)}.")
    if there:
        parts.append(f"Already on {title}: {', '.join(there)}.")
    parts.extend(
        f"{held.key} is {held.before} on {title}, not {held.after}: it wasn't changed. Only the "
        "Owner changes a value: call change_list_value to ask them."
        for held in addition.held
    )
    return ToolResult(text=" ".join(parts) or f"Nothing was added to {title}.")


def _entry(ctx: ToolContext, args: ChangeListValue) -> tuple[Note, EntryItem]:
    found = store.named(ctx.db, args.list)
    if found is None:
        raise NotProposable(f"There's no list named {args.list}: add_list_items makes one.")
    for item in found.items or ():
        if isinstance(item, EntryItem) and list_words(item.key) == list_words(args.key):
            return found, item
    raise NotProposable(f"{found.title} has no key {args.key}: add it with add_list_items.")


def _describe(ctx: ToolContext, args: ChangeListValue) -> ProposalText:
    if name_problem(args.list) is not None:
        raise NotProposable(name_problem(args.list) or "")
    found, entry = _entry(ctx, args)
    value = _one_line(args.value)
    if entry.value == value:
        raise NotProposable(f"{entry.key} is {value} in {found.title} already.")
    return ProposalText(
        title=f"Change {entry.key} from {entry.value} to {value} in {found.title}?",
        detail=(
            f"In the list {found.title}, {entry.key} is {entry.value}. Approve to change it to "
            f"{value}; Reject to keep it."
        ),
    )


def _change(ctx: ToolContext, args: ChangeListValue) -> ToolResult:
    value = _one_line(args.value)
    try:
        saved, changed = store.set_value(ctx.db, ctx.clock(), args.list, args.key, value)
    except ListRefused as refused:
        return ToolResult(text=f"It wasn't changed: {refused.words}")
    _mark_if_external(ctx, saved)
    if changed is None:
        return ToolResult(text=f"{args.key} is {value} in {saved.title} already.")
    words = f"Changed {changed.key} from {changed.before} to {changed.after} in {saved.title}."
    ctx.add_answer_line(words)
    return ToolResult(text=words)


tools = [
    GatewayTool(
        name="add_list_items",
        description=ADD_DESCRIPTION,
        step="Adding to a list",
        input=AddListItems,
        run=_add,
        max_calls_per_task=CALLS_PER_TASK,
        private_read=True,
    ),
    GatewayTool(
        name="change_list_value",
        description=CHANGE_DESCRIPTION,
        step="Changing a list value",
        input=ChangeListValue,
        run=_change,
        max_calls_per_task=CALLS_PER_TASK,
        proposal=ProposalKind(id="list_value", label="List value", describe=_describe),
        private_read=True,
    ),
]
