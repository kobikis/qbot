"""Waiting in a test for something the app does in its own time: `until` for anything, and
`settled`, `ended` or `task_at` for a Task. One that times out says what it last saw."""

import time
from collections.abc import Callable
from typing import Any

import httpx
from fastapi.testclient import TestClient

SECONDS = 20.0
STEP = 0.02


def until[T](
    check: Callable[[], T | None],
    what: str = "it",
    *,
    seconds: float = SECONDS,
    seen: Callable[[], object] | None = None,
) -> T:
    """What `check` returns once it is truthy. `what` names it if it never is, and `seen` says
    what there was instead (else what `check` last returned)."""
    deadline = time.monotonic() + seconds
    while True:
        found = check()
        if found:
            return found
        if time.monotonic() > deadline:
            last = found if seen is None else seen()
            raise AssertionError(f"Timed out waiting for {what}. Last seen: {last!r}")
        time.sleep(STEP)


def task_at(client: TestClient | httpx.Client, task_id: str, *statuses: str) -> dict[str, Any]:
    """The Task once its status is one of `statuses`."""
    view: dict[str, Any] = {}

    def there() -> bool:
        nonlocal view
        view = client.get(f"/api/tasks/{task_id}").json()
        return view["status"] in statuses

    until(there, f"the Task to be {' or '.join(statuses)}", seen=lambda: view)
    return view


def settled(client: TestClient | httpx.Client, task_id: str) -> dict[str, Any]:
    """The Task once it is done, failed or waiting for the Owner. A queued one hasn't started,
    so it isn't settled: a test about the queue asks for `task_at(..., "queued")`."""
    return task_at(client, task_id, "done", "failed", "waiting")


def ended(client: TestClient | httpx.Client, task_id: str) -> dict[str, Any]:
    """The Task once it is done or failed."""
    return task_at(client, task_id, "done", "failed")
