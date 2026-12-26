"""Attachments on a chat message: they reach that Task only. An image reaches the model as image
content on every model call of the Task, never into the saved Conversation state; audio and video
reach it by name only. Nothing is kept on disk."""

import base64
import time
from typing import Any, override

import pytest
from fastapi.testclient import TestClient
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage
from langchain_core.outputs import ChatGeneration, ChatResult

from qbot.agent.protocol import TaskRequest
from qbot.db import Database
from qbot.settings import Settings
from qbot.surfaces.words import FILES_UNUSED
from qbot.tasks.runner import InProcessAgentRunner
from support.authenticator import SoftAuthenticator
from support.clients import local_client, register_owner
from support.media import OGG, PNG

PHOTO = PNG + b"a-photo-only-this-task-sees"


class CapturingModel(BaseChatModel):
    """Plans once, then answers; remembers the first human message of each call."""

    seen: list[Any] = []  # noqa: RUF012

    @override
    def bind_tools(self, tools: Any, **kwargs: Any) -> Any:
        return self

    @property
    @override
    def _llm_type(self) -> str:
        return "capturing-fake"

    @override
    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: Any = None,
        **kwargs: Any,
    ) -> ChatResult:
        human = next(m for m in messages if isinstance(m, HumanMessage))
        self.seen.append(human.content)
        if len(self.seen) == 1:
            todos = [{"content": "Look at the photo", "status": "in_progress"}]
            reply = AIMessage(
                content="",
                tool_calls=[{"name": "write_todos", "args": {"todos": todos}, "id": "plan"}],
            )
        else:
            reply = AIMessage(content="It's a router.")
        return ChatResult(generations=[ChatGeneration(message=reply)])


@pytest.fixture
def model() -> CapturingModel:
    return CapturingModel(seen=[])


@pytest.fixture
def owner(settings: Settings, authenticator: SoftAuthenticator, model: CapturingModel) -> Any:
    def factory(_: TaskRequest) -> BaseChatModel:
        return model

    with local_client(
        settings, agent_runner=lambda gateway: InProcessAgentRunner(gateway, factory)
    ) as client:
        register_owner(client, authenticator)
        yield client


def _file(name: str, mime_type: str, data: bytes) -> dict[str, str]:
    return {"name": name, "mimeType": mime_type, "data": base64.b64encode(data).decode()}


def _ended(client: TestClient, task_id: str) -> dict[str, Any]:
    deadline = time.monotonic() + 10
    while (view := client.get(f"/api/tasks/{task_id}").json())["status"] == "working":
        assert time.monotonic() < deadline
        time.sleep(0.02)
    return view


def test_an_image_reaches_the_model_on_each_call_of_its_task_only(
    owner: TestClient, model: CapturingModel, settings: Settings
) -> None:
    response = owner.post(
        "/api/tasks",
        json={
            "text": "What is this?",
            "files": [_file("router.png", "image/png", PHOTO), _file("memo.ogg", "audio/ogg", OGG)],
        },
    )
    assert response.status_code == 201, response.text
    view = _ended(owner, response.json()["id"])

    assert view["answer"] == "It's a router."
    assert len(model.seen) == 2
    for content in model.seen:
        [text, image] = content
        assert text == {
            "type": "text",
            "text": "What is this?\n\n"
            "Attached to this message:\n"
            "- router.png (image 1, below)\n"
            "- memo.ogg (audio, which you can't hear: only its name)",
        }
        assert image == {
            "type": "image",
            "base64": base64.b64encode(PHOTO).decode(),
            "mime_type": "image/png",
        }
    # The Conversation's saved state names the files but holds no image.
    with Database(settings.db_path).connect() as db:
        blobs = [bytes(r[0]) for r in db.execute("SELECT checkpoint FROM agent_checkpoints")]
        blobs += [bytes(r[0]) for r in db.execute("SELECT value FROM agent_checkpoint_writes")]
    assert blobs
    marker = base64.b64encode(PHOTO).decode().encode()
    assert not any(marker in blob or PHOTO in blob for blob in blobs)
    assert any(b"router.png" in blob for blob in blobs)
    # Nothing of the file is kept on disk.
    assert not (settings.data_dir / "attachments").exists()


def test_a_message_without_files_reaches_the_model_as_plain_text(
    owner: TestClient, model: CapturingModel
) -> None:
    _ended(owner, owner.post("/api/tasks", json={"text": "Hello"}).json()["id"])

    assert model.seen[0] == "Hello"


@pytest.mark.parametrize(
    ("files", "detail"),
    [
        (
            [_file("a.png", "image/png", b"not a png")],
            "a.png isn't a image/png file: its contents don't match that type.",
        ),
        ([_file("x.png", "image/png", PNG)] * 11, "A message can carry at most 10 files."),
        (
            [_file("a.png", "image/png", PNG + bytes(13 * 1024 * 1024))] * 2,
            "The files on one message can be at most 25 MB together.",
        ),
        (
            [{"name": "a.png", "mimeType": "image/png", "data": "%%%"}],
            "a.png couldn't be read: send it again.",
        ),
    ],
)
def test_files_a_message_cant_carry_are_refused_in_words_and_start_no_task(
    owner: TestClient, model: CapturingModel, files: list[dict[str, str]], detail: str
) -> None:
    response = owner.post("/api/tasks", json={"text": "Look", "files": files})

    assert response.status_code in (413, 415, 422)
    assert response.json() == {"detail": detail}
    assert owner.get("/api/tasks").json() == []


def test_a_command_says_the_files_sent_with_it_werent_used(owner: TestClient) -> None:
    files = [_file("router.png", "image/png", PHOTO)]

    with_files = owner.post("/api/tasks", json={"text": "todo pay rent", "files": files})
    without = owner.post("/api/tasks", json={"text": "todos"})

    assert with_files.status_code == 200
    assert with_files.json()["reply"] == "Added to-do #1: pay rent"
    assert with_files.json()["notice"] == FILES_UNUSED
    assert without.json()["notice"] is None
    assert owner.get("/api/tasks").json() == []


def test_note_saves_a_note_with_its_files_and_links_to_it(owner: TestClient) -> None:
    files = [
        _file("receipt.png", "image/png", PHOTO),
        _file("bill.pdf", "application/pdf", b"%PDF-1.7"),
    ]

    response = owner.post(
        "/api/tasks", json={"text": "Note Receipt\nfrom the shop", "files": files}
    )

    [note] = owner.get("/api/notes").json()["notes"]
    assert (note["title"], note["text"]) == ("Receipt", "Receipt\nfrom the shop")
    assert [a["name"] for a in note["attachments"]] == ["receipt.png"]
    assert response.status_code == 200
    reply = response.json()
    assert (reply["reply"], reply["open"]) == ("Saved note: Receipt", f"/notes?note={note['id']}")
    assert reply["notice"].startswith("It doesn't hold bill.pdf: ")
    assert owner.get("/api/tasks").json() == []


def test_a_message_about_notes_is_still_a_question(owner: TestClient) -> None:
    response = owner.post("/api/tasks", json={"text": "notes about Lisbon?"})

    assert response.status_code == 201
    assert owner.get("/api/notes").json()["notes"] == []


def test_an_image_too_large_for_the_model_is_refused(owner: TestClient) -> None:
    files = [_file("scan.png", "image/png", PNG + bytes(5 * 1024 * 1024))]

    response = owner.post("/api/tasks", json={"text": "Read this", "files": files})

    assert response.status_code == 413
    assert response.json() == {
        "detail": "scan.png is too large for qbot to see: "
        "an image on a message can be at most 5 MB."
    }
