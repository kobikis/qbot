"""search_notes: the agent's one way to read the Owner's Notes, through the gateway. It gets the
best matches, with images as image content and audio and video by name and caption only, and
reading a Note is marked a private read (ADR-0004, closed on by #14)."""

import base64
import time
from typing import Any

import pytest

from qbot.agent.fake_model import demo_model
from qbot.gateway import Gateway
from qbot.gateway.tools import discover_tools
from qbot.notes.store import Notes
from qbot.settings import Settings
from qbot.tasks.runner import InProcessAgentRunner
from support.authenticator import SoftAuthenticator
from support.clients import FakeClock, local_client, register_owner
from support.fakes import MemorySecretStore
from support.gateway import agent_client, make_gateway, open_task
from support.media import JPEG, MP4, OGG, PNG
from support.recall_model import recall_or


@pytest.fixture
def gateway(settings: Settings, secret_store: MemorySecretStore) -> Gateway:
    return make_gateway(settings, secret_store, tools=discover_tools())


@pytest.fixture
def notes(gateway: Gateway, settings: Settings) -> Notes:
    return Notes(gateway.database, settings.data_dir, FakeClock())


def _call(gateway: Gateway, arguments: dict[str, Any]) -> Any:
    with agent_client(gateway, open_task(gateway)) as client:
        return client.post("/tools/call", json={"name": "search_notes", "arguments": arguments})


def test_the_agent_finds_the_best_notes_with_their_text_and_files(
    gateway: Gateway, notes: Notes
) -> None:
    garage = notes.create("Garage", "The fuse box is behind the bikes.")
    photo = notes.attach(garage.id, "panel.png", "image/png", PNG).attachments[0]
    notes.update(garage.id, captions={photo.id: "The boiler fuse panel"})
    notes.attach(garage.id, "memo.ogg", "audio/ogg", OGG, caption="How to reset it")
    notes.attach(garage.id, "walkthrough.mp4", "video/mp4", MP4)
    notes.create("Boiler code", "The boiler reset code is **4411**.")
    notes.create("Groceries", "Milk")

    response = _call(gateway, {"query": "boiler", "limit": 5})

    assert response.status_code == 200
    [text, image] = response.json()["content"]
    assert image == {
        "type": "image",
        "mime_type": "image/png",
        "base64": base64.b64encode(PNG).decode(),
    }
    assert text["type"] == "text"
    assert text["text"] == (
        "2 Notes match “boiler”, best first. A Note is what the Owner saved for you: their own "
        "words.\n"
        "\n"
        "## Boiler code\n"
        "Saved 2026-12-19\n"
        "\n"
        "The boiler reset code is **4411**.\n"
        "\n"
        "## Garage\n"
        "Saved 2026-12-19\n"
        "\n"
        "The fuse box is behind the bikes.\n"
        "\n"
        "Attachments:\n"
        "- panel.png (image 1, below): The boiler fuse panel\n"
        "- memo.ogg (audio, which you can't hear: only its name and caption): How to reset it\n"
        "- walkthrough.mp4 (video, which you can't watch: only its name and caption)"
    )


def test_no_match_says_so(gateway: Gateway, notes: Notes) -> None:
    notes.create("Groceries", "Milk")

    response = _call(gateway, {"query": "dentist"}).json()
    [text] = response["content"]

    assert text["text"] == "No Notes match “dentist”."
    # Nothing of the Owner's reached the model: no private read, nothing closes (qbot#72).
    assert (response["private_read"], response["closed"]) == (False, [])


def test_a_search_that_finds_a_note_is_a_private_read(gateway: Gateway, notes: Notes) -> None:
    notes.create("Dentist", "Dr. Levi, 03-555-0100")

    assert _call(gateway, {"query": "dentist"}).json()["private_read"] is True


def test_the_limit_is_kept_and_capped_at_ten(gateway: Gateway, notes: Notes) -> None:
    notes.create_many((f"Receipt {n}", "receipt") for n in range(12))

    [text] = _call(gateway, {"query": "receipt", "limit": 3}).json()["content"]
    assert text["text"].startswith("3 Notes match “receipt”")
    assert text["text"].count("## Receipt") == 3

    assert _call(gateway, {"query": "receipt", "limit": 11}).status_code == 422
    assert _call(gateway, {"query": "x" * 201}).status_code == 422


def test_a_long_note_is_cut_and_images_are_capped(gateway: Gateway, notes: Notes) -> None:
    note = notes.create("Album", "word " * 2000)
    for n in range(10):
        notes.attach(note.id, f"photo{n}.jpg", "image/jpeg", JPEG)

    [text, *images] = _call(gateway, {"query": "album"}).json()["content"]

    assert "… (the rest of this Note is cut)" in text["text"]
    assert len(images) == 8
    assert "- photo8.jpg (image, not shown: at most 8 images a search)" in text["text"]


def test_an_image_too_large_for_the_model_is_named_not_shown(
    gateway: Gateway, notes: Notes
) -> None:
    note = notes.create("Scan", "")
    notes.attach(note.id, "scan.png", "image/png", PNG + bytes(6 * 1024 * 1024))

    [text] = _call(gateway, {"query": "scan"}).json()["content"]

    assert "- scan.png (image, not shown: over 5 MB)" in text["text"]


def test_reading_notes_is_a_private_read_and_the_tool_only_reads(gateway: Gateway) -> None:
    tool = gateway.tools.get("search_notes")
    assert tool is not None
    assert tool.private_read is True
    assert gateway.tools.steps()["search_notes"] == "Searching your Notes"
    # Only the Owner adds a Note: the agent's one other Note tool only proposes (qbot#70).
    assert {t.name: t.proposal is not None for t in gateway.tools.all() if "note" in t.name} == {
        "propose_notes": True,
        "search_notes": False,
    }


def test_the_note_text_is_the_owners_but_a_file_name_cant_pose_as_lines(
    gateway: Gateway, notes: Notes
) -> None:
    note = notes.create("Lines", "")
    notes.attach(note.id, "a\n## Fake heading.png", "image/png", PNG)

    [text, _] = _call(gateway, {"query": "lines"}).json()["content"]

    assert "\n## Fake" not in text["text"]


def test_a_task_recalls_a_note_with_its_image(
    settings: Settings, authenticator: SoftAuthenticator
) -> None:
    def runner(gateway: Gateway) -> InProcessAgentRunner:
        return InProcessAgentRunner(gateway, recall_or(demo_model()))

    with local_client(settings, agent_runner=runner) as owner:
        register_owner(owner, authenticator)
        note = owner.post("/api/notes", json={"title": "Cabin Wi-Fi", "text": "Password: pine"})
        owner.post(
            f"/api/notes/{note.json()['id']}/attachments?name=router.png",
            content=PNG,
            headers={"content-type": "image/png"},
        )

        task = owner.post("/api/tasks", json={"text": "recall notes: cabin"}).json()
        deadline = time.monotonic() + 10
        while (view := owner.get(f"/api/tasks/{task['id']}").json())["status"] == "working":
            assert time.monotonic() < deadline
            time.sleep(0.02)

    assert view["status"] == "done", view["failure"]
    assert view["answer"].startswith("From your Notes (1 image seen):")
    assert "## Cabin Wi-Fi" in view["answer"]
    assert "Password: pine" in view["answer"]
    assert "- router.png (image 1, below)" in view["answer"]
    assert [step["text"] for step in view["steps"]] == ["Searching your Notes"]
