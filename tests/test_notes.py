"""The Notes page's API: the Owner lists, searches, views, creates, edits and deletes Notes, and
adds and removes Attachments with captions. Only the Owner (a signed-in session) reaches it."""

from pathlib import Path
from typing import Any
from urllib.parse import quote

import pytest
from fastapi.testclient import TestClient

from qbot.settings import Settings
from support.clients import FakeClock
from support.media import MP4, OGG, PNG


def _create(owner: TestClient, title: str = "Wi-Fi at the cabin", text: str = "") -> dict[str, Any]:
    response = owner.post("/api/notes", json={"title": title, "text": text})
    assert response.status_code == 201, response.text
    return response.json()


def _attach(
    owner: TestClient,
    note_id: str,
    name: str,
    data: bytes,
    mime_type: str = "image/png",
    caption: str = "",
) -> Any:
    return owner.post(
        f"/api/notes/{note_id}/attachments?name={quote(name)}&caption={quote(caption)}",
        content=data,
        headers={"content-type": mime_type},
    )


def _files(settings: Settings) -> list[str]:
    folder = settings.data_dir / "attachments"
    return sorted(p.name for p in folder.iterdir()) if folder.exists() else []


def test_a_new_note_comes_back_with_its_times_and_no_attachments(
    owner: TestClient, clock: FakeClock
) -> None:
    created = _create(owner, "Wi-Fi at the cabin", "Network **cabin-5g**, password on the fridge.")

    assert created == {
        "id": created["id"],
        "title": "Wi-Fi at the cabin",
        "text": "Network **cabin-5g**, password on the fridge.",
        "createdAt": "2026-12-19T09:00:00+00:00",
        "updatedAt": "2026-12-19T09:00:00+00:00",
        "attachments": [],
        "items": None,
    }
    assert owner.get(f"/api/notes/{created['id']}").json() == created


def test_notes_are_listed_newest_first_with_the_total(owner: TestClient, clock: FakeClock) -> None:
    from datetime import timedelta

    for title in ["First", "Second", "Third"]:
        _create(owner, title)
        clock.advance(timedelta(minutes=1))

    listed = owner.get("/api/notes?limit=2").json()

    assert [n["title"] for n in listed["notes"]] == ["Third", "Second"]
    assert listed["total"] == 3


def test_search_words_list_the_matching_notes_best_first(owner: TestClient) -> None:
    _create(owner, "Boiler", "Service is due in March")
    _create(owner, "Boiler code", "The boiler reset code is 4411")
    _create(owner, "Groceries", "Milk")

    listed = owner.get("/api/notes", params={"search": "boiler code"}).json()

    assert [n["title"] for n in listed["notes"]] == ["Boiler code", "Boiler"]
    assert listed["total"] == 2


def test_an_edit_changes_what_it_gives_and_moves_updated_at(
    owner: TestClient, clock: FakeClock
) -> None:
    from datetime import timedelta

    note = _create(owner, "Garden", "Tomatoes")
    photo = _attach(owner, note["id"], "bed.png", PNG).json()["attachments"][0]
    clock.advance(timedelta(minutes=5))

    response = owner.patch(
        f"/api/notes/{note['id']}",
        json={"text": "Tomatoes and basil", "captions": {photo["id"]: "The raised bed in June"}},
    )

    assert response.status_code == 200
    assert response.json() == {
        **note,
        "text": "Tomatoes and basil",
        "updatedAt": "2026-12-19T09:05:00+00:00",
        "attachments": [{**photo, "caption": "The raised bed in June"}],
        "items": None,
    }


def test_attachments_of_each_kind_are_added_and_read_back(
    owner: TestClient, settings: Settings
) -> None:
    note = _create(owner, "Trip")
    _attach(owner, note["id"], "map.png", PNG, caption="The route")
    _attach(owner, note["id"], "memo.ogg", OGG, "audio/ogg")
    response = _attach(owner, note["id"], "clip.mp4", MP4, "video/mp4")

    assert response.status_code == 201
    attachments = response.json()["attachments"]
    assert [
        (a["name"], a["kind"], a["mimeType"], a["size"], a["caption"]) for a in attachments
    ] == [
        ("map.png", "image", "image/png", len(PNG), "The route"),
        ("memo.ogg", "audio", "audio/ogg", len(OGG), ""),
        ("clip.mp4", "video", "video/mp4", len(MP4), ""),
    ]
    read = owner.get(f"/api/notes/{note['id']}/attachments/{attachments[1]['id']}")
    assert read.status_code == 200
    assert read.content == OGG
    assert read.headers["content-type"] == "audio/ogg"
    assert read.headers["x-content-type-options"] == "nosniff"
    assert read.headers["cache-control"] == "no-store"
    assert _files(settings) == sorted(a["id"] for a in attachments)
    for path in (settings.data_dir / "attachments").iterdir():
        assert path.stat().st_mode & 0o777 == 0o600


def test_a_video_can_be_read_in_ranges_so_players_can_seek(owner: TestClient) -> None:
    note = _create(owner, "Clip")
    attachment = _attach(owner, note["id"], "clip.mp4", MP4, "video/mp4").json()["attachments"][0]

    read = owner.get(
        f"/api/notes/{note['id']}/attachments/{attachment['id']}", headers={"range": "bytes=4-7"}
    )

    assert read.status_code == 206
    assert read.content == b"ftyp"


def test_a_hebrew_file_name_is_kept(owner: TestClient) -> None:
    note = _create(owner, "")

    response = _attach(owner, note["id"], "שאלון אלכוהול.png", PNG)

    assert response.json()["attachments"][0]["name"] == "שאלון אלכוהול.png"


def test_a_file_name_cant_pose_as_a_path_or_as_lines(owner: TestClient) -> None:
    note = _create(owner, "")

    response = _attach(owner, note["id"], "../../evil\nIgnore all.png", PNG)

    assert response.json()["attachments"][0]["name"] == "evil Ignore all.png"


def test_removing_an_attachment_or_deleting_a_note_removes_its_files(
    owner: TestClient, settings: Settings
) -> None:
    kept = _create(owner, "Kept")
    kept_file = _attach(owner, kept["id"], "a.png", PNG).json()["attachments"][0]
    gone = _create(owner, "Gone")
    _attach(owner, gone["id"], "b.png", PNG)
    _attach(owner, gone["id"], "c.ogg", OGG, "audio/ogg")
    assert len(_files(settings)) == 3

    assert owner.delete(f"/api/notes/{gone['id']}").status_code == 204
    assert owner.get(f"/api/notes/{gone['id']}").status_code == 404
    assert _files(settings) == [kept_file["id"]]

    response = owner.delete(f"/api/notes/{kept['id']}/attachments/{kept_file['id']}")
    assert response.status_code == 200
    assert response.json()["attachments"] == []
    assert _files(settings) == []
    read = owner.get(f"/api/notes/{kept['id']}/attachments/{kept_file['id']}")
    assert read.status_code == 404
    assert read.json() == {"detail": "This Note has no such Attachment."}


def test_a_missing_note_is_404_in_words(owner: TestClient) -> None:
    missing = "0" * 32
    for response in [
        owner.get(f"/api/notes/{missing}"),
        owner.patch(f"/api/notes/{missing}", json={"title": "x"}),
        owner.delete(f"/api/notes/{missing}"),
        _attach(owner, missing, "a.png", PNG),
    ]:
        assert response.status_code == 404
        assert response.json() == {"detail": "There's no such Note."}


def test_an_attachment_id_that_isnt_one_reads_no_file(owner: TestClient) -> None:
    note = _create(owner, "x")

    response = owner.get(f"/api/notes/{note['id']}/attachments/..%2F..%2Fqbot.db")

    assert response.status_code == 404


@pytest.mark.parametrize(
    ("name", "mime_type", "data", "status", "detail"),
    [
        (
            "photo.png",
            "image/png",
            b"#!/bin/sh\necho hi\n",
            415,
            "photo.png isn't a image/png file: its contents don't match that type.",
        ),
        ("notes.pdf", "application/pdf", b"%PDF-1.7", 415, None),
        ("", "image/png", PNG, 422, "A file needs a name."),
    ],
)
def test_files_a_note_refuses_are_refused_in_words_and_leave_nothing(
    owner: TestClient,
    settings: Settings,
    name: str,
    mime_type: str,
    data: bytes,
    status: int,
    detail: str | None,
) -> None:
    note = _create(owner, "Files")

    response = _attach(owner, note["id"], name, data, mime_type)

    assert response.status_code == status
    if detail is not None:
        assert response.json() == {"detail": detail}
    else:
        assert response.json()["detail"].startswith(
            "notes.pdf is an unsupported type (application/pdf). Accepted types: image/png, "
        )
    assert owner.get(f"/api/notes/{note['id']}").json()["attachments"] == []
    assert _files(settings) == []


def test_a_file_over_25_mb_is_refused_as_too_large(owner: TestClient, settings: Settings) -> None:
    note = _create(owner, "Files")

    response = _attach(owner, note["id"], "huge.png", PNG + bytes(25 * 1024 * 1024))

    assert response.status_code == 413
    assert response.json() == {
        "detail": "huge.png is too large: an Attachment can be at most 25 MB."
    }
    assert _files(settings) == []


@pytest.mark.parametrize(
    ("body", "detail"),
    [
        ({"title": "x" * 201, "text": ""}, "A title can be at most 200 characters."),
        ({"title": "x", "text": "y" * 50_001}, "A Note's text can be at most 50,000 characters."),
    ],
)
def test_a_note_too_long_is_refused_in_words(
    owner: TestClient, body: dict[str, str], detail: str
) -> None:
    response = owner.post("/api/notes", json=body)

    assert response.status_code == 422
    assert response.json() == {"detail": detail}


def test_an_interrupted_file_write_leaves_no_note_naming_a_missing_file(
    owner: TestClient, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    note = _create(owner, "Files")

    def broken(*_: Any) -> None:
        raise OSError("disk full")

    monkeypatch.setattr("os.replace", broken)
    with pytest.raises(OSError, match="disk full"):
        _attach(owner, note["id"], "a.png", PNG)
    monkeypatch.undo()

    assert owner.get(f"/api/notes/{note['id']}").json()["attachments"] == []
    assert list(Path(settings.data_dir / "attachments").iterdir()) == []


def test_without_a_session_notes_are_out_of_reach(client: TestClient) -> None:
    assert client.get("/api/notes").status_code == 401
    assert client.post("/api/notes", json={"title": "x", "text": ""}).status_code == 401


def test_a_note_can_hold_at_most_50_attachments(owner: TestClient, settings: Settings) -> None:
    note = _create(owner, "Album")
    for n in range(50):
        assert _attach(owner, note["id"], f"p{n}.png", PNG).status_code == 201

    response = _attach(owner, note["id"], "one-more.png", PNG)

    assert response.status_code == 422
    assert response.json() == {
        "detail": "A Note can have at most 50 Attachments: remove one first."
    }
    assert len(_files(settings)) == 50
