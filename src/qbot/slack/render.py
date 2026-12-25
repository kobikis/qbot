"""What qbot's Slack app says, in Block Kit (ported from software-factory's render.ts,
render-todos.ts, render-lists.ts, remember-proposals.ts and skill-offers.ts, with "the Assistant"
now qbot).

Words that may come from outside (a to-do or List item from mail, a Proposal's title, the
model's answer) go in `plain_text` blocks or as rich text read from Markdown, never as mrkdwn a
link or mention could hide in; the message's `text` (the notification) has them escaped.
"""

from typing import Any

from qbot.inbox.store import ProposalView, inbox_path
from qbot.lists.items import PlainItem, in_order, item_line, list_lines
from qbot.notes.store import Note
from qbot.skills.proposals import OfferView
from qbot.slack.api import Block
from qbot.slack.direction import RLM, marked, right_to_left
from qbot.slack.rich_text import rich_text, rich_text_blocks, rich_text_elements
from qbot.surfaces.words import SKIP, footer_lines
from qbot.tasks.service import TaskView
from qbot.todos.chat_commands import LISTED, NONE_OPEN, todo_line
from qbot.todos.store import Change, TodoView

type Rendered = tuple[str, list[Block]]
"""A message's text (its notification and fallback) and its blocks."""

PROPOSAL_APPROVE = "proposal_approve"
PROPOSAL_SECOND = "proposal_second"
PROPOSAL_REJECT = "proposal_reject"
# A Question's suggested answers, each button with an id of its own as Slack wants: its place.
QUESTION_ANSWERS = tuple(f"question_answer_{place}" for place in range(10))
ANSWER_HERE = "Reply in this thread with your answer."
ANSWER_IN_INBOX = "Answer it in qbot's Inbox, or with a button here."
# A link button: Slack opens its URL, and the click it sends is acknowledged and ignored (it is
# not in `ACTIONS`).
PROPOSAL_EDIT = "proposal_edit"
EDIT_BUTTON = "Edit…"
OPEN_IN_INBOX = "Open in the Inbox"
# A message holds at most 50 blocks: the heading, this many sections, and the buttons fit.
PROPOSAL_SECTIONS = 45
TOO_LONG_HERE = (
    "It's too long to show here whole: read it, and approve or reject it, in qbot's Inbox."
)
OFFER_YES = "skill_offer_yes"
OFFER_NO = "skill_offer_no"
TODO_DONE = "todo_done"
TODO_TOMORROW = "todo_snooze_tomorrow"
TODO_NEXT_WEEK = "todo_snooze_next_week"
LIST_TICK = "list_tick"
LIST_DELETE_YES = "list_delete_yes"
LIST_DELETE_NO = "list_delete_no"

TODO_ACTIONS: dict[str, Change] = {
    TODO_DONE: "done",
    TODO_TOMORROW: "snooze-tomorrow",
    TODO_NEXT_WEEK: "snooze-next-week",
}

ACTIONS = (
    PROPOSAL_APPROVE,
    PROPOSAL_SECOND,
    PROPOSAL_REJECT,
    *QUESTION_ANSWERS,
    OFFER_YES,
    OFFER_NO,
    *TODO_ACTIONS,
    LIST_TICK,
    LIST_DELETE_YES,
    LIST_DELETE_NO,
)

# Slack caps a section's text at 3000 characters, and a button's at 75.
SECTION_LIMIT = 3000
SECTION_LENGTH = 2900
BUTTON_LENGTH = 75
# Plain List items with a tick button: two rows of Slack's 25 elements.
TICK_BUTTONS = 50

NO_OWNER = (
    "qbot doesn't know who its owner is yet, so it answers no one here. Open qbot's "
    "Settings → Slack, start a claim, then DM me the code it shows."
)
CLAIMED = "You're now qbot's owner here. Ask me anything, in a DM or with a mention."
CLAIM_REFUSED = (
    "That claim didn't work. To claim qbot, start a claim in qbot's Settings → Slack, then DM me "
    "the one-time code it shows."
)
ANSWERED_BY_DM = "I've sent you that in a DM: what qbot keeps for you is for your eyes only."
NO_WORDS = "Your message had no words. What can I do for you?"
FILES_UNUSED = (
    "I did that without the files on your message: only a question or `note` takes files."
)
NO_ANSWER_TO_SAVE = (
    "There's no answer of qbot's here to save as a Skill. Say `save as skill` (or "
    "`save as skill &lt;name&gt;`) in the thread of the answer you want to save."
)


def escape(text: str) -> str:
    """Slack mrkdwn treats these three characters as control characters."""
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def unescape(text: str) -> str:
    """Undoes the escaping Slack applies to the text of incoming messages."""
    return text.replace("&lt;", "<").replace("&gt;", ">").replace("&amp;", "&")


def _cut(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _plain(text: str) -> Block:
    return {"type": "section", "text": {"type": "plain_text", "text": text, "emoji": False}}


def _reading(text: str) -> str:
    """Hebrew words marked to read right to left, unless the marks no longer fit a section."""
    if not right_to_left(text):
        return text
    turned = marked(text)
    return turned if len(turned) <= SECTION_LIMIT else text


def _plain_sections(text: str, *, exact: bool = False) -> list[Block]:
    """Plain words in sections Slack takes: lines kept together while they fit. `exact`: shown
    with no marks added, as what the Owner approves is."""
    sections: list[str] = []
    for line in text.split("\n"):
        while len(line) > SECTION_LENGTH:
            sections.append(line[:SECTION_LENGTH])
            line = line[SECTION_LENGTH:]
        if sections and len(sections[-1]) + len(line) + 1 <= SECTION_LENGTH:
            sections[-1] = f"{sections[-1]}\n{line}"
        else:
            sections.append(line)
    kept = [section for section in sections if section.strip() != ""]
    return [_plain(section if exact else _reading(section)) for section in kept]


def _button(action_id: str, label: str, value: str, style: str | None = None) -> dict[str, Any]:
    button: dict[str, Any] = {
        "type": "button",
        "action_id": action_id,
        "value": value,
        "text": {"type": "plain_text", "text": _cut(label, BUTTON_LENGTH), "emoji": False},
    }
    if style is not None:
        button["style"] = style
    return button


def _link(label: str, value: str, url: str) -> dict[str, Any]:
    """A button that opens `url` (a page of the web UI); its click changes nothing here."""
    return _button(PROPOSAL_EDIT, label, value) | {"url": url}


# --- A Task's answer ---


def answer(task: TaskView) -> Rendered:
    """qbot's answer as a Slack message: the Markdown it wrote read as rich text (its first table
    a table block), then the app's lines under it in italics."""
    footer = footer_lines(task)
    footer_text = [f"_{escape(line)}_" for line in footer]
    if task.status == "failed":
        text = "\n".join([f"qbot couldn't do that: {escape(task.failure or '')}", *footer_text])
        return text, [rich_text(text)]
    text = "\n".join([f"*qbot:* {escape(task.answer or '')}", *footer_text])
    if task.plain:
        # qbot's own words, which may quote someone's mail subject: plain text, never Markdown.
        plain = _plain_sections(f"qbot: {task.answer or ''}")
        if footer:
            plain.append(rich_text("\n".join(footer_text)))
        return text, plain
    blocks = rich_text_blocks(task.answer or "", "markdown")
    name = f"{RLM}qbot:" if right_to_left(task.answer or "") else "qbot:"
    label: dict[str, Any] = {"type": "text", "text": f"{name} ", "style": {"bold": True}}
    first = blocks[0]
    opening = first["elements"] if first["type"] == "rich_text" else None
    if opening is not None and opening[0]["type"] == "rich_text_section":
        opening[0] = {**opening[0], "elements": [label, *opening[0]["elements"]]}
    else:
        heading = {"type": "rich_text_section", "elements": [{**label, "text": name}]}
        if opening is not None:
            opening.insert(0, heading)
        else:
            blocks.insert(0, {"type": "rich_text", "elements": [heading]})
    if footer:
        italic = rich_text_elements("\n".join(footer_text))
        if blocks[-1]["type"] == "rich_text":
            blocks[-1]["elements"].extend(italic)
        else:
            blocks.append({"type": "rich_text", "elements": italic})
    return text, blocks


# --- A Proposal, with Approve and Reject ---


def proposal(view: ProposalView, origin: str) -> Rendered:
    """A Proposal as its own message: what would happen, in plain text, with its kind's Approve
    word (and its second button's) and Reject while it waits, and how it was decided after. An
    editable field's text shows under the detail as it is: Edit… opens the Proposal's page in
    the web Inbox at `origin` (`Settings.origin`), where it is edited."""
    heading = f"{view.kindLabel}: {view.title}"
    sections = _plain_sections(view.detail, exact=True)
    edit_text = view.edit_text()
    if view.edit is not None and edit_text is not None:
        sections += _plain_sections(f"{view.edit.label}:\n{edit_text}")
    blocks = [_plain(_cut(heading, SECTION_LENGTH)), *sections[:PROPOSAL_SECTIONS]]
    if view.status == "waiting" and len(sections) > PROPOSAL_SECTIONS:
        # Too long to show whole: no button approves what the Owner couldn't read here.
        blocks = [
            *blocks[:PROPOSAL_SECTIONS],
            _plain(TOO_LONG_HERE),
            {
                "type": "actions",
                "block_id": f"proposal:{view.id}",
                "elements": [_link(OPEN_IN_INBOX, view.id, f"{origin}{inbox_path(view.id)}")],
            },
        ]
        return f"Waiting for your approval in qbot's Inbox: {escape(heading)}", blocks
    if view.status == "waiting":
        text = f"Waiting for your approval: {escape(heading)}"
        buttons = [_button(PROPOSAL_APPROVE, view.approveLabel, view.id, "primary")]
        if view.secondLabel is not None:
            buttons.append(_button(PROPOSAL_SECOND, view.secondLabel, view.id))
        if view.edit is not None:
            buttons.append(_link(EDIT_BUTTON, view.id, f"{origin}{inbox_path(view.id)}"))
        buttons.append(_button(PROPOSAL_REJECT, "Reject", view.id))
        blocks.append({"type": "actions", "block_id": f"proposal:{view.id}", "elements": buttons})
        return text, blocks
    outcome = view.outcome()
    blocks.append({"type": "context", "elements": [{"type": "mrkdwn", "text": f"*{outcome}*"}]})
    return f"{outcome}: {escape(heading)}", blocks


def decision_refused(error: str) -> str:
    return f"Couldn't do that: {escape(error)}"


def question(view: ProposalView, *, in_thread: bool) -> Rendered:
    """A Question as its own message: a button for each suggested answer and Skip while it waits,
    and the Owner's answer after. `in_thread`: a reply in its thread answers it."""
    heading = f"{view.kindLabel}: {view.title}"
    # What an MCP server asks to confirm: only its buttons answer it, and it's shown exactly. Its
    # detail is short enough to always fit (`qbot.mcp.confirming`, and the call's own limit).
    decision = view.question is not None and view.question.choicesOnly
    sections = _plain_sections(view.detail, exact=decision)
    if decision and len(sections) > PROPOSAL_SECTIONS:
        sections = [*sections[:PROPOSAL_SECTIONS], _plain(TOO_LONG_HERE)]
    blocks = [_plain(_cut(heading, SECTION_LENGTH)), *sections]
    if view.status == "waiting":
        choices = [] if view.question is None else view.question.choices
        buttons = [
            _button(action_id, choice, view.id)
            for action_id, choice in zip(QUESTION_ANSWERS, choices, strict=False)
        ]
        buttons.append(_button(PROPOSAL_REJECT, "Reject" if decision else SKIP, view.id))
        if not decision:
            blocks.append(_plain(ANSWER_HERE if in_thread else ANSWER_IN_INBOX))
        blocks.append({"type": "actions", "block_id": f"proposal:{view.id}", "elements": buttons})
        return f"qbot asks: {escape(view.title)}", blocks
    outcome = view.outcome()
    if view.question is not None and view.question.answer is not None:
        outcome = f"{outcome}: {view.question.answer}"
    blocks.append(_plain(_reading(_cut(outcome, SECTION_LENGTH))))
    return escape(f"{outcome}\n{heading}"), blocks


# --- A Skill offer ---


def offer(view: OfferView) -> Rendered:
    """A Skill offer as its own message under the answer: the question with its two buttons
    while it waits, and what the Owner chose after."""
    blocks = [_plain(view.line)]
    if view.status == "waiting":
        blocks.append(
            {
                "type": "actions",
                "block_id": f"skill-offer:{view.kind}",
                "elements": [
                    _button(OFFER_YES, view.yes, view.id, "primary"),
                    _button(OFFER_NO, view.no, view.id),
                ],
            }
        )
    return escape(view.line), blocks


# --- To-dos ---


def todos(open_: list[TodoView]) -> Rendered:
    """`todos`: the open ones, overdue first, each with Done, Tomorrow and Next week."""
    if not open_:
        return escape(NONE_OPEN), [_plain(NONE_OPEN)]
    heading = f"*To-dos* ({len(open_)} open)"
    listed = open_[:LISTED]
    more = [f"…and {len(open_) - LISTED} more on the To-dos page."] if len(open_) > LISTED else []
    blocks: list[Block] = [{"type": "section", "text": {"type": "mrkdwn", "text": heading}}]
    for todo in listed:
        blocks.append(
            {
                "type": "section",
                "block_id": f"todo-text:{todo.id}",
                "text": {
                    "type": "plain_text",
                    "text": _reading(_cut(todo_line(todo), SECTION_LENGTH)),
                },
            }
        )
        blocks.append(
            {
                "type": "actions",
                "block_id": f"todo:{todo.id}",
                "elements": [
                    _button(TODO_DONE, "Done", todo.id),
                    _button(TODO_TOMORROW, "Tomorrow", todo.id),
                    _button(TODO_NEXT_WEEK, "Next week", todo.id),
                ],
            }
        )
    blocks.extend({"type": "context", "elements": [{"type": "mrkdwn", "text": m}]} for m in more)
    text = "\n".join([heading, *(f"• {escape(todo_line(t))}" for t in listed), *more])
    return text, blocks


# --- Lists ---


def tick_value(list_id: str, item_id: str) -> str:
    return f"{list_id}:{item_id}"


def parse_tick_value(value: str) -> tuple[str, str] | None:
    list_id, colon, item_id = value.partition(":")
    if not colon or not list_id or not item_id or len(value) > 200:
        return None
    return list_id, item_id


def a_list(note: Note) -> Rendered:
    """A List: its name and counts, entries, open items then ticked ones, in plain text, with a
    tick button for each of the first 50 plain items."""
    items = note.items or ()
    lines = list_lines(note.title, items)
    blocks = _plain_sections("\n".join(lines))
    ticks = [item for item in in_order(items) if isinstance(item, PlainItem)][:TICK_BUTTONS]
    for at in range(0, len(ticks), 25):
        blocks.append(
            {
                "type": "actions",
                "elements": [
                    _button(LIST_TICK, item_line(item), tick_value(note.id, item.id))
                    for item in ticks[at : at + 25]
                ],
            }
        )
    return "\n".join(escape(line) for line in lines), blocks


def confirm_delete(words: str, list_id: str) -> Rendered:
    return escape(words), [
        _plain(words),
        {
            "type": "actions",
            "elements": [
                _button(LIST_DELETE_YES, "Delete", list_id, "danger"),
                _button(LIST_DELETE_NO, "Keep", list_id),
            ],
        },
    ]


def mrkdwn(text: str) -> Rendered:
    """qbot's own mrkdwn (never words from outside)."""
    return text, [rich_text(text)]


def words(text: str) -> Rendered:
    """Plain words from the app (a chat command's reply): never read as mrkdwn."""
    return escape(text), _plain_sections(text) or [_plain(" ")]
