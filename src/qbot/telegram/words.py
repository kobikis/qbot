"""What qbot's Telegram bot says (ported from software-factory's packages/telegram `render.ts`,
`render-todos.ts`, `render-lists.ts`, `skill-offers.ts` and `fit.ts`). Plain text: the bot sends
no parse mode, so nothing anyone wrote (qbot, a mail's subject, a List item) is read as
formatting or a link. Everything here fits one Telegram message (4096 characters): an answer is
cut and says so, while the lines under it stay whole; a list shortens its lines with "…"."""

import re
from dataclasses import dataclass

from qbot.gateway.tools import Choice
from qbot.inbox.store import ProposalView
from qbot.lists.items import PlainItem, counts, in_order, item_line
from qbot.notes.store import Note
from qbot.skills.proposals import OfferView
from qbot.surfaces.owners import CODE_MINUTES
from qbot.surfaces.words import SKIP, cost_line
from qbot.tasks.service import TaskView
from qbot.telegram.api import MAX_MESSAGE_LENGTH, Keyboard
from qbot.todos.chat_commands import LISTED, NONE_OPEN
from qbot.todos.store import TodoView

WORKING = "Asked qbot. It's working on it."
OWNER_ONLY = "This bot answers its owner only."
GROUPS = "This bot works only in a private chat with its owner."
NOT_PAIRED = (
    "This bot isn't paired with its owner yet. The owner makes a pairing code in qbot's "
    "Settings → Telegram and sends /pair and the code here."
)
PAIRED = "Paired: you're qbot's owner on Telegram. Send me a message to ask qbot."
# The same words for a wrong, expired or used code, so a guess learns nothing.
PAIR_REFUSED = (
    "That pairing code didn't work. Make a new one in qbot's Settings → Telegram and send it "
    f"within {CODE_MINUTES} minutes."
)
TEXT_ONLY = "I read text, photos, files, audio and video only. Send your request as one of those."
NEW_CONVERSATION = "New conversation: your next message starts fresh."
IN_CHAT = "Telegram didn't take the answer: it's in qbot's own chat."
OWNER_ONLY_BUTTON = "Only qbot's owner can decide that."
NOT_OURS = "That button isn't one of qbot's."
HELP = (
    "Send me a message and qbot works on it; its answer comes here, and so does anything it "
    "wants your approval for or asks you. A reply to one of its answers, or a message within 30 "
    "minutes of the last one, continues that conversation; /new starts a fresh one. Photos, files "
    "and video go with the message.\n"
    '"note …" saves a Note (with the files on the message). "todo …" adds a to-do and '
    '"todos" lists yours, with Done and Snooze buttons. "list groceries: milk, eggs" adds to '
    'a list ("list phones: dana: 054…" keeps a number), "list groceries" shows it with tick '
    'buttons and "lists" lists yours. "remember …" keeps a fact qbot gets with every '
    'question; "facts" lists them. "schedule every day at 9 …" has qbot do something '
    'regularly, once you approve; "schedules" lists yours. To hear when something happens, '
    'send watch, where to look and then what to do, e.g. "watch github review_requested '
    'owner/repo then tell me"; "watches" lists yours. "save as skill", as a reply to an '
    "answer, drafts a Skill from it, for your approval."
)
CUT = "\n[Cut to fit one Telegram message: the whole answer is in qbot's chat.]"
NO_ANSWER_TO_SAVE = (
    'There\'s no answer of qbot\'s here to save as a Skill. Reply "save as skill" (or "save as '
    'skill <name>") to the answer you want to save.'
)
FILE_TOO_BIG = (
    "That file is over 20 MB, more than Telegram lets qbot download. Add it to a Note in "
    "qbot's Notes instead."
)


def save_refused(why: str) -> str:
    return f"Couldn't save that as a Skill: {why}"


def couldnt_ask(why: str) -> str:
    return f"Couldn't ask qbot: {why}"


# --- Fitting one message ---


def ellipsized(text: str, room: int) -> str:
    """`text`, or as much of it as fits in `room` characters with "…" at the end."""
    return text if len(text) <= room else text[: max(0, room - 1)] + "…"


def line_room(count: int, around: int) -> int:
    """The characters each of `count` lines may have when they share one message with `around`
    characters of heading and footer lines (each line with its newline)."""
    return (MAX_MESSAGE_LENGTH - around) // max(1, count) - 1


# --- Tasks ---


def task_ended(task: TaskView) -> str:
    """A Task's answer, or why it couldn't do it, with the lines under it (what qbot did, then
    the model and cost) whole. Too long for one message, the answer is cut and says so."""
    failed = task.status == "failed"
    footer = list(task.lines)
    cost = None if failed else cost_line(task)
    if cost is not None:
        footer.append(cost)
    said = f"qbot couldn't do that: {task.failure or ''}" if failed else (task.answer or "")
    whole = "\n\n".join([said, *footer])
    if len(whole) <= MAX_MESSAGE_LENGTH:
        return whole
    under = sum(len(line) + 2 for line in footer)
    room = MAX_MESSAGE_LENGTH - under - len(CUT)
    return "\n\n".join([said[: max(0, room)] + CUT, *footer])


def schedule_run_started(number: int, text: str, late: bool) -> str:
    started = f"Running schedule #{number}: {text}"
    return f"{started}\n(Late: it was missed while qbot was off.)" if late else started


# --- Proposals (the Inbox) ---

TOO_LONG_HERE = (
    "It's too long to show here whole: read it, and approve or reject it, in qbot's Inbox."
)


EDIT_BUTTON = "Edit…"

ANSWER_HERE = "Send me your answer, or /new first to ask something else."
REPLY_TO_ANSWER = "Reply to this message with your answer."


def question(view: ProposalView, *, here: bool) -> tuple[str, Keyboard | None]:
    """A Question waiting for the Owner's answer: a button for each suggested answer, then Skip.
    `here`: the next message in this chat answers it; otherwise only a reply to it does. One only
    its buttons answer (what an MCP server asks to confirm) is a decision, so like a Proposal it
    gets no buttons when it is too long to read whole here."""
    if view.question is not None and view.question.choicesOnly:
        return _confirmation(view, view.question.choices)
    how = ANSWER_HERE if here else REPLY_TO_ANSWER
    detail = view.detail.strip()
    whole = "\n\n".join([f"{view.kindLabel}: {view.title}", *([detail] if detail else []), how])
    choices = [] if view.question is None else view.question.choices
    keyboard: Keyboard = [
        *([(choice, f"qa:{view.id}:{place}")] for place, choice in enumerate(choices)),
        [(SKIP, f"pr:{view.id}")],
    ]
    return ellipsized(whole, MAX_MESSAGE_LENGTH), keyboard


def _confirmation(view: ProposalView, choices: list[str]) -> tuple[str, Keyboard | None]:
    head = f"{view.kindLabel}: {view.title}"
    body = view.detail.strip()
    whole = f"{head}\n\n{body}"
    if len(whole) > MAX_MESSAGE_LENGTH:
        return _too_long(head, body), None
    return whole, [
        *([(choice, f"qa:{view.id}:{place}")] for place, choice in enumerate(choices)),
        [("Reject", f"pr:{view.id}")],
    ]


def _too_long(head: str, body: str) -> str:
    room = MAX_MESSAGE_LENGTH - len(head) - len(TOO_LONG_HERE) - 4
    return f"{head}\n\n{ellipsized(body, room)}\n\n{TOO_LONG_HERE}"


def proposal(view: ProposalView) -> tuple[str, Keyboard | None]:
    """A Proposal waiting for the Owner, with its buttons (a kind's second approve button
    beside its first). An editable field's text shows under the detail as it is: Edit… answers
    with the link to its page in the web Inbox, where it is edited (Telegram refuses a button
    that opens a localhost address). One too long to read whole here gets no buttons: the Owner
    never approves what they couldn't read."""
    head = f"{view.kindLabel}: {view.title}"
    body = view.detail.strip()
    edit_text = view.edit_text()
    if view.edit is not None and edit_text is not None:
        body = f"{body}\n\n{view.edit.label}:\n{edit_text}".strip()
    whole = f"{head}\n\n{body}" if body else head
    if len(whole) <= MAX_MESSAGE_LENGTH:
        last = [("Reject", f"pr:{view.id}")]
        if view.edit is not None:
            last.insert(0, (EDIT_BUTTON, f"pe:{view.id}"))
        if view.secondLabel is None:
            return whole, [[(view.approveLabel, f"pa:{view.id}"), *last]]
        return whole, [
            [(view.approveLabel, f"pa:{view.id}"), (view.secondLabel, f"ps:{view.id}")],
            last,
        ]
    return _too_long(head, body), None


def proposal_decided(view: ProposalView) -> str:
    head = f"{view.kindLabel}: {view.title}"
    outcome = view.outcome()
    if view.question is not None and view.question.answer is not None:
        return ellipsized(f"{head}\n{outcome}: {view.question.answer}", MAX_MESSAGE_LENGTH)
    return f"{head}\n{outcome}." if outcome else head


@dataclass(frozen=True)
class ProposalPress:
    """A Proposal button: approve (with which button) or reject, and the Proposal's id. `answer`:
    the place of the suggested answer pressed, for a Question."""

    approve: bool
    choice: Choice
    proposal_id: str
    answer: int | None = None


_PROPOSAL_DATA = re.compile(r"p([ars]):([0-9a-f]{32})")
_ANSWER_DATA = re.compile(r"qa:([0-9a-f]{32}):([0-9])")
_EDIT_DATA = re.compile(r"pe:([0-9a-f]{32})")


def proposal_press(data: str) -> ProposalPress | None:
    if (picked := _ANSWER_DATA.fullmatch(data)) is not None:
        return ProposalPress(
            approve=True, choice="approve", proposal_id=picked[1], answer=int(picked[2])
        )
    match = _PROPOSAL_DATA.fullmatch(data)
    if match is None:
        return None
    return ProposalPress(
        approve=match[1] != "r",
        choice="second" if match[1] == "s" else "approve",
        proposal_id=match[2],
    )


def pressed(view: ProposalView) -> str:
    """What the button's press is answered with."""
    if view.question is not None:
        return f"{view.outcome()}."
    return "Approved." if view.status == "approved" else "Rejected."


def edit_press(data: str) -> str | None:
    """The Proposal whose Edit… was pressed."""
    match = _EDIT_DATA.fullmatch(data)
    return None if match is None else match[1]


EDIT_ANSWER = "Its link is below."


def edit_link(url: str) -> str:
    return f"Edit it in qbot's Inbox, then choose there (on the Mac qbot runs on):\n{url}"


# --- Skill offers ---


def offer(view: OfferView) -> tuple[str, Keyboard | None]:
    if view.status != "waiting":
        return view.line, None
    return view.line, [[(view.yes, f"oy:{view.id}"), (view.no, f"on:{view.id}")]]


_OFFER_DATA = re.compile(r"o([yn]):([0-9a-f]{32})")


def offer_press(data: str) -> tuple[bool, str] | None:
    match = _OFFER_DATA.fullmatch(data)
    return None if match is None else (match[1] == "y", match[2])


# --- To-dos ---

_TODO_CHANGES = {"d": "done", "t": "snooze-tomorrow", "w": "snooze-next-week"}
_TODO_DATA = re.compile(r"t([dtw]):([0-9a-f]{32})")


def todos(open_: list[TodoView]) -> tuple[str, Keyboard | None]:
    """`todos`: the open ones, overdue first, each with Done, Tomorrow and Next week. Each line
    is shortened as needed so the whole list fits one message."""
    if not open_:
        return NONE_OPEN, None
    listed = open_[:LISTED]
    more = [f"…and {len(open_) - LISTED} more on the To-dos page."] if len(open_) > LISTED else []
    heading = f"To-dos ({len(open_)} open):"
    room = line_room(len(listed), sum(len(line) + 1 for line in [heading, *more]))
    lines: list[str] = []
    for todo in listed:
        number = f"#{todo.number} "
        due = f" ({todo.dueText})" if todo.dueText is not None else ""
        lines.append(f"{number}{ellipsized(todo.text, room - len(number) - len(due))}{due}")
    keyboard: Keyboard = [
        [
            (f"Done #{t.number}", f"td:{t.id}"),
            ("Tomorrow", f"tt:{t.id}"),
            ("Next week", f"tw:{t.id}"),
        ]
        for t in listed
    ]
    return "\n".join([heading, *lines, *more]), keyboard


def todo_press(data: str) -> tuple[str, str] | None:
    """A to-do button's change ("done", "snooze-tomorrow", "snooze-next-week") and to-do id."""
    match = _TODO_DATA.fullmatch(data)
    return None if match is None else (_TODO_CHANGES[match[1]], match[2])


def todo_changed(todo: TodoView) -> str:
    if todo.status == "done":
        return f"Done: {todo.text}"
    if todo.snoozedUntil is None:
        return todo.text
    return f"Snoozed until {todo.snoozedUntil}: {todo.text}"


# --- Lists ---

TICK_BUTTONS = 50
_TICK_DATA = re.compile(r"lt:([0-9a-f]{32})")
_DELETE_DATA = re.compile(r"l([yn]):([0-9a-f]{32})")


def shown_list(note: Note) -> tuple[str, Keyboard | None]:
    """A List: its name and counts, entries, open items then ticked ones, each line shortened as
    needed so the whole List fits one message, with a tick button for each of the first 50
    plain items."""
    items = in_order(note.items or ())
    heading = f"{note.title} ({counts(items)})"
    room = line_room(len(items), len(heading) + 1)
    ticks = [item for item in items if isinstance(item, PlainItem)][:TICK_BUTTONS]
    text = "\n".join([heading, *(ellipsized(item_line(item), room) for item in items)])
    keyboard: Keyboard = [[(ellipsized(item_line(item), 60), f"lt:{item.id}")] for item in ticks]
    return text, keyboard or None


def tick_press(data: str) -> str | None:
    """A tick button's item id."""
    match = _TICK_DATA.fullmatch(data)
    return None if match is None else match[1]


def delete_buttons(list_id: str, labels: tuple[str, str]) -> Keyboard:
    return [[(labels[0], f"ly:{list_id}"), (labels[1], f"ln:{list_id}")]]


def delete_press(data: str) -> tuple[bool, str] | None:
    """Delete (True) or Keep under `list delete`, and the List's id."""
    match = _DELETE_DATA.fullmatch(data)
    return None if match is None else (match[1] == "y", match[2])
