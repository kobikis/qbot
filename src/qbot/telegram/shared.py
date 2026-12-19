"""Words every chat Surface (Telegram, Slack) needs and none owns: a Task's progress line, its
cost line, `note …`, and audio with no words. Nothing here knows Telegram.

Kept small on purpose: Slack (#20) is built alongside and may grow a surface-neutral module of
its own; the two fold together when both are merged.
"""

import re
from datetime import datetime

from qbot.tasks.service import TaskView

# --- A Task's progress (twin of web/src/pages/chat/progress.ts and cost.ts) ---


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


def status_line(task: TaskView, now: datetime) -> str:
    """The Task's status in one line: "Working (1m 20s): Searching your Notes · 2 of 5 done",
    "Waiting (12s)", "Waiting for your approval in the Inbox", "Done in 2m 05s", "Failed after
    7s"."""
    if task.status == "done":
        return f"Done in {_worked(task, now)}"
    if task.status == "failed":
        return f"Failed after {_worked(task, now)}"
    if task.status == "queued":
        return f"Waiting ({_worked(task, now)})"
    if task.status == "waiting":
        return "Waiting for your approval in the Inbox"
    latest = f": {task.steps[-1].text}" if task.steps else ""
    done = sum(1 for step in task.plan if step.status == "completed")
    count = f" · {done} of {len(task.plan)} done" if task.plan else ""
    return f"Working ({_worked(task, now)}){latest}{count}"


def usd(amount: float) -> str:
    """ "$1.23"; a cost below a cent is "under $0.01", never "$0.00"."""
    if 0 < amount < 0.005:
        return "under $0.01"
    return f"${amount:.2f}"


def cost_line(task: TaskView) -> str | None:
    """What it ran on and what it cost: "Sonnet 5.5 · $0.06 · 25.0k tokens"."""
    if task.model is None:
        return None
    cost = task.cost
    if cost is None:
        return task.model
    total = cost.inputTokens + cost.outputTokens + cost.cacheWriteTokens + cost.cacheReadTokens
    short = (
        f"{total / 1_000_000:.1f}M"
        if total >= 1_000_000
        else f"{total / 1000:.1f}k"
        if total >= 1000
        else str(total)
    )
    spent = "free" if cost.usd == 0 else usd(cost.usd)
    return f"{task.model} · {spent} · {short} tokens"


# --- What the Owner sends ---

CANT_LISTEN = "I can't listen to audio yet, so send it as text, or save it with `note`."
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
