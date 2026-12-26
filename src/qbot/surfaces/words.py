"""The words Slack and Telegram both say: about a Task, the same as the web's (`web/src/pages/
chat/progress.ts` and `cost.ts`, ported from software-factory's assistant-task-progress.ts), and
about what the Owner sends (`note …`, audio with no words). Nothing here knows a Surface."""

import re
from datetime import datetime, timedelta

from qbot.tasks.service import TaskCost, TaskView

WORKING = "Asked qbot. It's working on it."
"""The message a Task asked on a Surface posts at once, then edits as it works. Slack deletes it
once the answer is there."""

STATUS_EDIT_EVERY = timedelta(seconds=10)
"""The least time between two edits of that message."""

WAITING_FOR_ANSWER = "Waiting for your answer"
SKIP = "Skip"
"""A Question's button for carrying on without an answer."""

OWNER_ONLY = "Only qbot's owner can ask qbot."
"""What anyone but the Owner is told, whatever they sent: nothing runs."""


def duration_text(seconds: float) -> str:
    """A duration as people say it: "45s", "2m 05s", "1h 02m"."""
    whole = max(0, int(seconds))
    if whole < 60:
        return f"{whole}s"
    minutes = whole // 60
    if minutes < 60:
        return f"{minutes}m {whole % 60:02d}s"
    return f"{minutes // 60}h {minutes % 60:02d}m"


def _worked(task: TaskView, now: datetime) -> str:
    started = datetime.fromisoformat(task.startedAt)
    ended = datetime.fromisoformat(task.endedAt) if task.endedAt is not None else now
    return duration_text((ended - started).total_seconds())


def working_on(task: TaskView) -> str:
    """What Slack's own status says after qbot's name: "is working: Searching your Notes"."""
    latest = f": {task.steps[-1].text}" if task.steps else " on it…"
    return f"is working{latest}"


def status_line(task: TaskView, now: datetime) -> str:
    """The Task's status in one line: "Working (1m 20s): Searching your Notes · 1 of 2 done",
    "Waiting (12s)", "Waiting for your approval", "Waiting for your answer", "Done in
    2m 05s", "Failed after 7s"."""
    if task.status == "done":
        return f"Done in {_worked(task, now)}"
    if task.status == "failed":
        return f"Failed after {_worked(task, now)}"
    if task.status == "queued":
        return f"Waiting ({_worked(task, now)})"
    if task.status == "waiting":
        if task.question is not None:
            return WAITING_FOR_ANSWER
        return "Waiting for your approval"
    latest = f": {task.steps[-1].text}" if task.steps else ""
    done = sum(1 for item in task.plan if item.status == "completed")
    plan = f" · {done} of {len(task.plan)} done" if task.plan else ""
    return f"Working ({_worked(task, now)}){latest}{plan}"


def usd(amount: float) -> str:
    """ "$1.23"; a cost below a cent is "under $0.01", never "$0.00"."""
    if 0 < amount < 0.005:
        return "under $0.01"
    return f"${amount:.2f}"


def _tokens(cost: TaskCost) -> str:
    total = cost.inputTokens + cost.outputTokens + cost.cacheWriteTokens + cost.cacheReadTokens
    if total >= 1_000_000:
        return f"{total / 1_000_000:.1f}M tokens"
    if total >= 1000:
        return f"{total / 1000:.1f}k tokens"
    return f"{total} tokens"


def cost_line(task: TaskView) -> str | None:
    """ "Sonnet 5.6 · $0.06 · 25.0k tokens", "qwen3:8b on Ollama · free · 300 tokens"."""
    if task.model is None:
        return None
    if task.cost is None:
        return task.model
    spent = "free" if task.cost.usd == 0 else usd(task.cost.usd)
    return f"{task.model} · {spent} · {_tokens(task.cost)}"


# --- What the Owner sends ---

CANT_LISTEN = (
    "I only listen to messages you record here, not to audio files. Send it as text, or save it "
    "with `note`."
)
LISTENING = "Listening…"
"""Said at once for a recording, then edited to what qbot heard."""
HEARD_LENGTH = 1500
FILES_ONLY = "Here are some files."
"""What a message with files and no words asks."""
FILES_UNUSED = (
    "I did that without the files on your message: only a question or `note` takes files."
)
"""Said after a chat command's reply, when the message had files (`qbot.surfaces.intake`)."""
NOTE_TITLE_LENGTH = 80
_NOTE = re.compile(r"note(?:\s|$)", re.I)
_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def audio_only(text: str, mime_types: list[str]) -> str | None:
    """What to say instead of starting a Task when the message has no words and only audio."""
    if text.strip() or not mime_types:
        return None
    return CANT_LISTEN if all(t.startswith("audio/") for t in mime_types) else None


def parse_chat_note(text: str, surface: str, now: datetime) -> tuple[str, str] | None:
    """The Note a chat message saves (`note …`, ported from software-factory's chat-notes.ts):
    its title and text, or None when it isn't one. The text is everything after `note`; the
    title its first line, cut at 80 characters, or with no words "Note from Telegram, 16 Dec 2026
    14:05" (the Mac's own time)."""
    trimmed = text.strip()
    if _NOTE.match(trimmed) is None:
        return None
    body = trimmed[len("note") :].strip()
    first = next((line.strip() for line in body.splitlines() if line.strip()), None)
    if first is None:
        local = now.astimezone()
        stamp = f"{local.day} {_MONTHS[local.month - 1]} {local.year} {local:%H:%M}"
        return f"Note from {surface}, {stamp}", body
    return first[:NOTE_TITLE_LENGTH], body


def heard_words(text: str) -> str:
    """What qbot heard in a recording, so the Owner sees a word it got wrong: its start, when it
    is long."""
    shown = text if len(text) <= HEARD_LENGTH else f"{text[:HEARD_LENGTH].rstrip()}…"
    return f"Heard: “{shown}”"


def spoken_message(typed: str, heard: list[str]) -> str:
    """The message a Task gets: what was typed with the recordings, then what they say."""
    return "\n\n".join(part for part in (typed.strip(), *heard) if part)


def note_saved(title: str) -> str:
    return f"Saved note: {title}"
