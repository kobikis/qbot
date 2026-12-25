"""Deleting a Conversation (`DELETE /api/conversations/<id>`): everything it said is gone from
the database file, what the Owner got out of it stays, and what it cost still counts."""

import json
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage

from qbot.agent.fake_model import scripted
from qbot.agent.protocol import TaskRequest
from qbot.conversations.delete import BUSY, BY_CONVERSATION, BY_TASK, DRAFTING, KEPT
from qbot.db import Database
from qbot.settings import Settings
from qbot.tasks.runner import InProcessAgentRunner
from support.agents import TalkingModels
from support.authenticator import SoftAuthenticator
from support.clients import FakeClock, local_client, register_owner


@pytest.fixture
def models() -> TalkingModels:
    return TalkingModels()


@pytest.fixture
def chat(
    settings: Settings, authenticator: SoftAuthenticator, models: TalkingModels, clock: FakeClock
) -> Iterator[TestClient]:
    with local_client(
        settings, clock=clock, agent_runner=lambda gateway: InProcessAgentRunner(gateway, models)
    ) as client:
        register_owner(client, authenticator)
        yield client


def database(client: TestClient) -> Database:
    app = client.app
    assert isinstance(app, FastAPI)
    return app.state.database


def ask(client: TestClient, text: str, conversation: str | None = None) -> dict[str, Any]:
    body = {"text": text} | ({} if conversation is None else {"conversation": conversation})
    response = client.post("/api/tasks", json=body)
    assert response.status_code == 201, response.text
    return response.json()


def until(client: TestClient, task_id: str, *statuses: str) -> dict[str, Any]:
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        view = client.get(f"/api/tasks/{task_id}").json()
        if view["status"] in statuses:
            return view
        time.sleep(0.02)
    raise AssertionError(f"The Task was never {statuses}.")


def answered(client: TestClient, text: str, conversation: str | None = None) -> dict[str, Any]:
    return until(client, ask(client, text, conversation)["id"], "done")


def in_the_files(path: Path, word: str) -> bool:
    """Whether `word` is anywhere in the database's own files, unlisted pages included."""
    files = path.parent.glob(f"{path.name}*")
    return any(word.encode() in file.read_bytes().lower() for file in files)


def test_a_deleted_conversation_leaves_nothing_it_said(chat: TestClient) -> None:
    first = answered(chat, "Where is the zanzibarian key?")
    conversation = first["conversationId"]
    second = answered(chat, "And the zanzibarian lock?", conversation)
    other = answered(chat, "Plan my day")
    path = database(chat).path
    assert in_the_files(path, "zanzibarian")

    assert chat.delete(f"/api/conversations/{conversation}").status_code == 204

    listed = chat.get("/api/conversations").json()
    assert [c["id"] for c in listed["conversations"]] == [other["conversationId"]]
    assert listed["count"] == 1
    for task in (first, second):
        assert chat.get(f"/api/tasks/{task['id']}").status_code == 404
    assert chat.get("/api/tasks", params={"conversation": conversation}).status_code == 404
    remembered = chat.get("/api/memory").json()["entries"]
    assert [entry["request"] for entry in remembered] == ["Plan my day"]
    assert not in_the_files(path, "zanzibarian")
    # The other Conversation goes on, with its earlier turn.
    assert answered(chat, "And tomorrow?", other["conversationId"])["status"] == "done"


def test_a_message_to_a_deleted_conversation_is_refused(chat: TestClient) -> None:
    conversation = answered(chat, "Plan my day")["conversationId"]
    chat.delete(f"/api/conversations/{conversation}")

    again = chat.delete(f"/api/conversations/{conversation}")
    message = chat.post("/api/tasks", json={"text": "And?", "conversation": conversation})

    assert (again.status_code, message.status_code) == (404, 404)


def test_a_conversation_at_work_isnt_deleted_until_its_done(
    chat: TestClient, models: TalkingModels
) -> None:
    gate = models.hold("Plan my year")
    task = ask(chat, "Plan my year")
    path = f"/api/conversations/{task['conversationId']}"

    refused = chat.delete(path)
    assert (refused.status_code, refused.json()["detail"]) == (409, BUSY)

    gate.set()
    until(chat, task["id"], "done")
    assert chat.delete(path).status_code == 204


def test_a_conversation_being_made_into_a_skill_waits_for_the_draft(
    chat: TestClient, models: TalkingModels
) -> None:
    source = answered(chat, "Check my zanzibarian flights")
    draft_id = "draft-1"
    with database(chat).connect() as db:
        db.execute(
            "INSERT INTO tasks (id, text, status, started_at) "
            "VALUES (?, 'save as skill', 'working', '2026-12-19T09:00:00+00:00')",
            (draft_id,),
        )
        db.execute(
            "INSERT INTO skill_drafts (task_id, source_task_id, request) VALUES (?, ?, ?)",
            (draft_id, source["id"], source["text"]),
        )
    path = f"/api/conversations/{source['conversationId']}"

    refused = chat.delete(path)
    assert (refused.status_code, refused.json()["detail"]) == (409, DRAFTING)

    with database(chat).connect() as db:
        db.execute("UPDATE tasks SET status = 'done' WHERE id = ?", (draft_id,))
    assert chat.delete(path).status_code == 204
    # The request it was drafted from goes too; the drafting Task is another Conversation's.
    assert not in_the_files(database(chat).path, "zanzibarian")
    assert chat.get(f"/api/tasks/{draft_id}").status_code == 200


def test_what_the_owner_got_out_of_it_stays(
    settings: Settings, authenticator: SoftAuthenticator
) -> None:
    def model(_: TaskRequest) -> BaseChatModel:
        call = {"name": "add_todo", "args": {"text": "Call the dentist"}, "id": "c1"}
        return scripted(AIMessage(content="", tool_calls=[call]), "Added it.")

    with local_client(
        settings, agent_runner=lambda gateway: InProcessAgentRunner(gateway, model)
    ) as client:
        register_owner(client, authenticator)
        task = answered(client, "Remind me to call the dentist")
        [before] = client.get("/api/todos").json()["open"]
        assert before["taskText"] == "Remind me to call the dentist"

        assert client.delete(f"/api/conversations/{task['conversationId']}").status_code == 204

        [todo] = client.get("/api/todos").json()["open"]
    assert (todo["text"], todo["taskText"]) == ("Call the dentist", None)


def test_its_cost_still_counts_against_the_monthly_limit(chat: TestClient) -> None:
    task = answered(chat, "Plan my day")
    cost = {"usd": 1.25, "inputTokens": 1, "outputTokens": 1}
    with database(chat).connect() as db:
        db.execute("UPDATE tasks SET cost = ? WHERE id = ?", (json.dumps(cost), task["id"]))
    assert chat.get("/api/model").json()["monthSpentUsd"] == 1.25

    assert chat.delete(f"/api/conversations/{task['conversationId']}").status_code == 204

    assert chat.get("/api/model").json()["monthSpentUsd"] == 1.25


def test_every_table_that_names_a_task_or_conversation_is_deleted_from_or_kept_on_purpose(
    chat: TestClient,
) -> None:
    names = {"task_id", "thread_id", "conversation_id"}
    found: set[str] = set()
    with database(chat).read() as db:
        tables = db.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()
        for table in (row["name"] for row in tables):
            columns = {row["name"] for row in db.execute(f"PRAGMA table_info({table})")}
            if columns & names:
                found.add(table)
    # Memory's entries go through Memory's own forgetting, which also clears its search index.
    assert found == {*BY_TASK, *BY_CONVERSATION, *KEPT, "memory_entries"}
