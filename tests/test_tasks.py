"""Tasks from the Chat page: ask, follow the progress live, get the answer. The agent runs
in-process on the scripted fake model, through the gateway."""

import json
import time
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from qbot.agent.fake_model import demo_model
from qbot.agent.protocol import TaskRequest
from qbot.db import Database
from qbot.gateway import Gateway
from qbot.settings import Settings
from qbot.tasks.runner import InProcessAgentRunner
from qbot.tasks.service import NO_ANSWER, RESTARTED
from support.agents import LinesRunner
from support.authenticator import SoftAuthenticator
from support.clients import FakeClock, local_client, register_owner
from support.fakes import MemorySecretStore


def _ask(client: TestClient, text: str = "What should I pack for Lisbon?") -> dict[str, Any]:
    response = client.post("/api/tasks", json={"text": text})
    assert response.status_code == 201, response.text
    return response.json()


def _follow(client: TestClient, task_id: str) -> list[dict[str, Any]]:
    """Every view of the Task the SSE stream sends, until it ends."""
    views: list[dict[str, Any]] = []
    with client.stream("GET", f"/api/tasks/{task_id}/events") as response:
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/event-stream")
        for line in response.iter_lines():
            if line.startswith("data: "):
                views.append(json.loads(line.removeprefix("data: ")))
    return views


def _ended(client: TestClient, task_id: str) -> dict[str, Any]:
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        view = client.get(f"/api/tasks/{task_id}").json()
        if view["status"] != "working":
            return view
        time.sleep(0.02)
    raise AssertionError("The Task didn't end.")


@pytest.fixture
def lines_owner(
    settings: Settings, authenticator: SoftAuthenticator, request: pytest.FixtureRequest
):
    runner: LinesRunner = request.param
    with local_client(settings, agent_runner=lambda _: runner) as client:
        register_owner(client, authenticator)
        yield client, runner


def test_a_question_shows_the_plan_and_steps_live_then_the_answer(owner: TestClient) -> None:
    asked = _ask(owner)
    views = _follow(owner, asked["id"])

    assert asked["status"] == "working"
    assert asked["text"] == "What should I pack for Lisbon?"
    first, last = views[0], views[-1]
    assert first["status"] in {"working", "done"}
    assert last["status"] == "done"
    assert last["answer"].startswith("## A scripted answer")
    assert "You asked: *What should I pack for Lisbon?*" in last["answer"]
    assert last["plan"] == [
        {"text": "Read the question", "status": "completed"},
        {"text": "Write the answer", "status": "in_progress"},
    ]
    assert [step["text"] for step in last["steps"]] == ["Updating its Plan", "Updating its Plan"]
    assert last["stepCount"] == 2
    assert last["endedAt"] is not None
    assert last["failure"] is None


def test_the_latest_tasks_are_listed_oldest_first(owner: TestClient) -> None:
    first = _ask(owner, "one")
    _ended(owner, first["id"])
    second = _ask(owner, "two")
    _ended(owner, second["id"])

    assert [task["text"] for task in owner.get("/api/tasks").json()] == ["one", "two"]


def test_an_empty_question_is_refused(owner: TestClient) -> None:
    response = owner.post("/api/tasks", json={"text": "   "})

    assert response.status_code == 400
    assert response.json() == {"detail": "Ask qbot something first."}


def test_an_unknown_task_is_not_found(owner: TestClient) -> None:
    assert owner.get("/api/tasks/nope").json() == {"detail": "There's no such Task."}
    assert owner.get("/api/tasks/nope/events").status_code == 404


def _app(client: TestClient) -> FastAPI:
    app = client.app
    assert isinstance(app, FastAPI)
    return app


def _step(tool: str) -> str:
    return json.dumps({"type": "step", "tool": tool})


@pytest.mark.parametrize(
    "lines_owner",
    [
        LinesRunner(
            [
                "not json",
                json.dumps({"type": "step", "tool": "write_todos", "extra": 1}),
                _step("<script>alert(1)</script>"),
                _step("grep"),
                json.dumps(
                    {
                        "type": "plan",
                        "items": [
                            {"text": "Read\nthe inbox " + "x" * 200, "status": "completed"},
                            {"text": "Hack the planet", "status": "exploded"},
                            {"text": "   ", "status": "pending"},
                        ],
                    }
                ),
                json.dumps({"type": "answer", "text": "Here you go."}),
                json.dumps({"type": "answer", "text": "A second answer is ignored."}),
            ]
        )
    ],
    indirect=True,
)
def test_what_the_agent_reports_is_checked_and_capped(
    lines_owner: tuple[TestClient, LinesRunner],
) -> None:
    client, _ = lines_owner
    view = _ended(client, _ask(client)["id"])

    assert [step["text"] for step in view["steps"]] == ["Using a tool", "Using its scratch space"]
    [item] = view["plan"]
    assert item["status"] == "completed"
    assert len(item["text"]) == 80
    assert item["text"].startswith("Read the inbox xxx")
    assert item["text"].endswith("…")
    assert view["answer"] == "Here you go."


@pytest.mark.parametrize("lines_owner", [LinesRunner([_step("grep")])], indirect=True)
def test_an_agent_that_stops_without_an_answer_fails_the_task(
    lines_owner: tuple[TestClient, LinesRunner],
) -> None:
    client, _ = lines_owner
    view = _ended(client, _ask(client)["id"])

    assert view["status"] == "failed"
    assert view["failure"] == NO_ANSWER
    assert view["answer"] is None


@pytest.mark.parametrize(
    "lines_owner",
    [LinesRunner([json.dumps({"type": "failed", "reason": "qbot's agent failed:\nboom"})])],
    indirect=True,
)
def test_an_agent_failure_is_shown_in_one_line(
    lines_owner: tuple[TestClient, LinesRunner],
) -> None:
    client, _ = lines_owner
    view = _ended(client, _ask(client)["id"])

    assert view["failure"] == "qbot's agent failed: boom"


@pytest.mark.parametrize(
    "lines_owner",
    [LinesRunner(unavailable="Docker isn't running, so qbot's agent can't start.")],
    indirect=True,
)
def test_when_the_agent_cant_start_the_task_says_why(
    lines_owner: tuple[TestClient, LinesRunner],
) -> None:
    client, _ = lines_owner
    view = _ended(client, _ask(client)["id"])

    assert view["status"] == "failed"
    assert view["failure"] == "Docker isn't running, so qbot's agent can't start."


@pytest.mark.parametrize(
    "lines_owner", [LinesRunner([json.dumps({"type": "answer", "text": "ok"})])], indirect=True
)
def test_each_task_gets_its_own_gateway_key_which_ends_with_it(
    lines_owner: tuple[TestClient, LinesRunner],
) -> None:
    client, runner = lines_owner
    _ended(client, _ask(client)["id"])
    _ended(client, _ask(client)["id"])

    first, second = runner.requests
    assert isinstance(first, TaskRequest)
    assert len(first.key) == 64
    assert first.key != second.key
    assert first.key not in repr(first)
    gateway: Gateway = _app(client).state.gateway
    assert gateway.grants.find(first.key) is None


def test_a_task_left_working_by_the_last_run_fails_when_qbot_starts(
    settings: Settings, authenticator: SoftAuthenticator
) -> None:
    hung = LinesRunner()
    with local_client(settings, agent_runner=lambda _: hung) as client:
        register_owner(client, authenticator)
        database: Database = _app(client).state.database
        with database.connect() as db:
            db.execute(
                "INSERT INTO tasks (id, text, status, started_at) "
                "VALUES ('old', 'hi', 'working', '2026-12-19T08:00:00+00:00')"
            )

    with local_client(settings, secret_store=MemorySecretStore(), clock=FakeClock()) as client:
        database: Database = _app(client).state.database
        with database.connect() as db:
            row = db.execute("SELECT status, failure FROM tasks WHERE id = 'old'").fetchone()

    assert (row["status"], row["failure"]) == ("failed", RESTARTED)


def test_the_progress_streams_while_the_agent_works(
    settings: Settings, authenticator: SoftAuthenticator
) -> None:
    def slow(gateway: Gateway) -> InProcessAgentRunner:
        return InProcessAgentRunner(gateway, demo_model(delay=0.05))

    with local_client(settings, agent_runner=slow) as client:
        register_owner(client, authenticator)
        views = _follow(client, _ask(client)["id"])

    working = [view for view in views if view["status"] == "working"]
    assert any(view["plan"] and view["answer"] is None for view in working)
    assert views[-1]["status"] == "done"
