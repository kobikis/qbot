"""The words Slack and Telegram say about a Task, the same as the web's (`web/src/pages/chat/
progress.ts` and `cost.ts`, ported from software-factory's assistant-task-progress.ts)."""

from datetime import datetime, timedelta

from qbot.tasks.service import TaskCost, TaskView

WORKING = "Asked qbot. It's working on it."
"""The message a Task asked on a Surface posts at once, then edits as it works."""

STATUS_EDIT_EVERY = timedelta(seconds=10)
"""The least time between two edits of that message."""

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


def status_line(task: TaskView, now: datetime) -> str:
    """The Task's status in one line: "Working (1m 20s): Searching your Notes · 1 of 2 done",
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
    """ "Sonnet 5.5 · $0.06 · 25.0k tokens", "qwen3:8b on Ollama · free · 300 tokens"."""
    if task.model is None:
        return None
    if task.cost is None:
        return task.model
    spent = "free" if task.cost.usd == 0 else usd(task.cost.usd)
    return f"{task.model} · {spent} · {_tokens(task.cost)}"


def footer_lines(task: TaskView) -> list[str]:
    """The app's lines under an answer: what qbot did ("Added 1 to-do."), then what it ran on and
    cost. Made from the Task, never picked out of the answer's text."""
    cost = cost_line(task)
    return [*task.lines, *([cost] if cost is not None else [])]
