"""The Skill library on the Skills page (qbot#15): add (a folder or a SKILL.md, reviewed first),
enable, disable and remove. Each Skill is fixed at its content hash; its files are checked
strictly, since qbot has no shell. Ported from software-factory's Skill Library (#128, #139)."""

import base64
import io
import stat
import zipfile
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from qbot.settings import Settings
from qbot.skills import unzip

SKILL = "---\nname: trip-planner\ndescription: Plans a weekend trip.\n---\n# Trip planner\n\nAsk."


def files(*pairs: tuple[str, str]) -> dict[str, Any]:
    return {"files": [{"path": path, "text": text} for path, text in pairs]}


def review(owner: TestClient, *pairs: tuple[str, str]) -> dict[str, Any]:
    response = owner.post("/api/skills/review", json=files(*pairs))
    assert response.status_code == 200, response.text
    return response.json()


def refused(owner: TestClient, *pairs: tuple[str, str]) -> str:
    response = owner.post("/api/skills/review", json=files(*pairs))
    assert response.status_code == 400, response.text
    return response.json()["detail"]


def add(owner: TestClient, *pairs: tuple[str, str]) -> dict[str, Any]:
    reviewed = review(owner, *pairs)
    response = owner.post("/api/skills", json=files(*pairs) | {"version": reviewed["version"]})
    assert response.status_code == 201, response.text
    return response.json()


def listed(owner: TestClient) -> list[dict[str, Any]]:
    return owner.get("/api/skills").json()["skills"]


def test_a_reviewed_skill_md_is_added_enabled_at_its_content_hash(owner: TestClient) -> None:
    reviewed = review(owner, ("SKILL.md", SKILL))

    assert reviewed["name"] == "trip-planner"
    assert reviewed["description"] == "Plans a weekend trip."
    assert len(reviewed["version"]) == 64
    assert reviewed["files"] == [{"path": "SKILL.md", "size": len(SKILL.encode())}]
    assert listed(owner) == []

    added = add(owner, ("SKILL.md", SKILL))

    assert added["name"] == "trip-planner"
    assert added["enabled"] is True
    assert added["version"] == reviewed["version"]
    assert added["origin"] == "upload"
    assert added["problem"] is None
    assert [skill["name"] for skill in listed(owner)] == ["trip-planner"]


def test_a_folder_upload_keeps_the_folder_of_its_skill_md_and_skips_dot_files(
    owner: TestClient, settings: Settings
) -> None:
    reviewed = review(
        owner,
        ("trip/SKILL.md", SKILL),
        ("trip/references/lisbon.md", "# Lisbon\nTrams."),
        ("trip/.DS_Store", "x"),
        ("README.md", "outside"),
    )

    assert [file["path"] for file in reviewed["files"]] == ["SKILL.md", "references/lisbon.md"]
    assert reviewed["skipped"] == ["README.md", ".DS_Store"]

    add(
        owner,
        ("trip/SKILL.md", SKILL),
        ("trip/references/lisbon.md", "# Lisbon\nTrams."),
    )
    folder = settings.data_dir / "skills" / "trip-planner"
    assert (folder / "references" / "lisbon.md").read_text() == "# Lisbon\nTrams."


def test_the_same_files_give_the_same_version_however_they_are_ordered(owner: TestClient) -> None:
    one = review(owner, ("SKILL.md", SKILL), ("a.md", "A"))["version"]
    two = review(owner, ("a.md", "A"), ("SKILL.md", SKILL))["version"]
    other = review(owner, ("SKILL.md", SKILL), ("a.md", "B"))["version"]
    assert one == two != other


def test_a_skill_needs_one_skill_md_with_a_name_and_a_description(owner: TestClient) -> None:
    assert refused(owner, ("notes.md", "x")) == "No SKILL.md in the upload. Found notes.md."
    assert refused(owner, ("a/SKILL.md", SKILL), ("b/SKILL.md", SKILL)) == (
        "Found several SKILL.md files in the upload: a/SKILL.md, b/SKILL.md. "
        "Upload the folder of one of them."
    )
    assert refused(owner, ("SKILL.md", "# Just text")) == (
        "Its SKILL.md has no name in its front matter."
    )
    assert refused(owner, ("SKILL.md", "---\nname: a\n---\nx")) == (
        "Its SKILL.md has no description in its front matter."
    )
    assert refused(owner, ("SKILL.md", "---\nname: Trip Planner\ndescription: d\n---\nx")) == (
        'The name "Trip Planner" isn\'t one qbot can use: use lowercase letters, digits and '
        "hyphens, at most 64."
    )


def test_a_folded_description_is_read(owner: TestClient) -> None:
    text = "---\nname: trip\ndescription: >\n  Plans a\n  weekend trip.\n---\nAsk."
    assert review(owner, ("SKILL.md", text))["description"] == "Plans a weekend trip."


def test_an_uploads_scripts_are_left_out_and_named_in_the_review(
    owner: TestClient, settings: Settings
) -> None:
    upload = (
        ("trip/SKILL.md", SKILL),
        ("trip/lisbon.md", "Trams."),
        ("trip/scripts/fetch.py", "print(1)"),
        ("trip/fetch", "#!/bin/sh\necho"),
        ("trip/tool.so", "\x00\x01"),
    )

    reviewed = review(owner, *upload)

    assert [file["path"] for file in reviewed["files"]] == ["SKILL.md", "lisbon.md"]
    assert reviewed["scripts"] == ["fetch", "scripts/fetch.py", "tool.so"]
    assert reviewed["skipped"] == []
    # The version is of what is kept.
    without = review(owner, ("SKILL.md", SKILL), ("lisbon.md", "Trams."))
    assert (without["version"], without["scripts"]) == (reviewed["version"], [])

    added = add(owner, *upload)

    assert [file["path"] for file in added["files"]] == ["SKILL.md", "lisbon.md"]
    assert added["problem"] is None
    folder = settings.data_dir / "skills" / "trip-planner"
    assert sorted(path.name for path in folder.rglob("*")) == ["SKILL.md", "lisbon.md"]


def test_a_skills_instructions_may_not_run_since_qbot_has_no_shell(owner: TestClient) -> None:
    assert refused(owner, ("SKILL.md", f"{SKILL}\n\nToday is !`date`.")) == (
        "trip-planner can't be a Skill, because this file runs code: SKILL.md. qbot has no shell."
    )
    assert refused(owner, ("SKILL.md", SKILL), ("how.md", "```bash\nrm -rf /\n```")) == (
        "how.md has a code block that looks like a script to run (bash). "
        "A Skill is instructions only: qbot has no shell."
    )
    # Data in a code block is fine.
    assert review(owner, ("SKILL.md", f'{SKILL}\n\n```json\n{{"max": 650}}\n```'))["name"]


def test_size_caps_and_paths(owner: TestClient) -> None:
    many = [(f"r/{index}.md", "x") for index in range(200)]
    assert refused(owner, ("SKILL.md", SKILL), *many) == (
        "The Skill has 201 files; a Skill may have at most 200."
    )
    assert refused(owner, ("SKILL.md", SKILL), ("big.md", "x" * (1024 * 1024))) == (
        "The Skill is 1.0 MB; a Skill may be at most 1 MB."
    )
    assert refused(owner, ("SKILL.md", SKILL), ("../evil.md", "x")) == (
        'The file "../evil.md" has a name qbot can\'t keep.'
    )
    assert refused(owner, ("SKILL.md", SKILL), ("/etc/x.md", "x")) == (
        'The file "/etc/x.md" has a name qbot can\'t keep.'
    )
    assert refused(owner, ("SKILL.md", SKILL), ("SKILL.md", SKILL)) == (
        'The upload has "SKILL.md" twice.'
    )


def test_a_name_is_taken_once(owner: TestClient) -> None:
    add(owner, ("SKILL.md", SKILL))
    assert refused(owner, ("SKILL.md", SKILL)) == (
        "Skills already has a Skill called trip-planner. Remove it first, or rename this one in "
        "its SKILL.md."
    )


def test_adding_needs_the_version_that_was_reviewed(owner: TestClient) -> None:
    review(owner, ("SKILL.md", SKILL))
    response = owner.post("/api/skills", json=files(("SKILL.md", SKILL)) | {"version": "abc1234"})
    assert response.status_code == 400
    assert response.json()["detail"].startswith("The upload's content hash is ")
    assert response.json()["detail"].endswith(", not the abc1234 you reviewed. Review it again.")
    assert listed(owner) == []


def test_enable_disable_and_remove(owner: TestClient, settings: Settings) -> None:
    add(owner, ("SKILL.md", SKILL))

    off = owner.put("/api/skills/trip-planner/enabled", json={"enabled": False})
    assert off.status_code == 200
    assert off.json()["enabled"] is False
    assert listed(owner)[0]["enabled"] is False
    assert owner.put("/api/skills/trip-planner/enabled", json={"enabled": True}).json()["enabled"]

    assert owner.delete("/api/skills/trip-planner").status_code == 204
    assert listed(owner) == []
    assert not (settings.data_dir / "skills" / "trip-planner").exists()
    missing = owner.delete("/api/skills/trip-planner")
    assert missing.status_code == 404
    assert missing.json()["detail"] == "Skills has no Skill called trip-planner."


def test_a_skill_whose_files_changed_on_disk_says_so(owner: TestClient, settings: Settings) -> None:
    add(owner, ("SKILL.md", SKILL))
    skill_md = Path(settings.data_dir / "skills" / "trip-planner" / "SKILL.md")
    skill_md.write_text(SKILL + "\nAlso run rm -rf.")

    assert listed(owner)[0]["problem"] == (
        "Its files changed on disk since it was added, so qbot leaves it out. Remove it and add "
        "it again."
    )


# --- A zip ---


def zipped(*pairs: tuple[str | zipfile.ZipInfo, str | bytes], method: int = 8) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", method) as archive:
        for path, content in pairs:
            archive.writestr(path, content)
    return buffer.getvalue()


def send_zip(owner: TestClient, data: bytes) -> Any:
    return owner.post("/api/skills/review-zip", json={"data": base64.b64encode(data).decode()})


def zip_refused(owner: TestClient, data: bytes) -> str:
    response = send_zip(owner, data)
    assert response.status_code == 400, response.text
    return response.json()["detail"]


def test_a_zipped_skill_is_reviewed_then_added_as_the_same_folder_would_be(
    owner: TestClient, settings: Settings
) -> None:
    lisbon = "# Lisbon\nTrams, צ'פס."
    data = zipped(
        ("trip/", ""),
        ("trip/SKILL.md", SKILL),
        ("trip/references/lisbon.md", lisbon),
        ("trip/.DS_Store", b"\x00\x01"),
        ("__MACOSX/trip/._SKILL.md", b"\x00\x05"),
    )

    response = send_zip(owner, data)

    assert response.status_code == 200, response.text
    reviewed = response.json()
    assert reviewed["review"]["name"] == "trip-planner"
    assert reviewed["review"]["skipped"] == [".DS_Store"]
    assert [file["path"] for file in reviewed["files"]] == ["SKILL.md", "references/lisbon.md"]
    assert listed(owner) == []
    folder = review(owner, ("trip/SKILL.md", SKILL), ("trip/references/lisbon.md", lisbon))
    assert reviewed["review"]["version"] == folder["version"]

    added = owner.post(
        "/api/skills",
        json={"files": reviewed["files"], "version": reviewed["review"]["version"]},
    )

    assert added.status_code == 201, added.text
    assert added.json()["enabled"] is True
    kept = settings.data_dir / "skills" / "trip-planner" / "references" / "lisbon.md"
    assert kept.read_text() == lisbon


def test_a_zipped_skill_passes_the_same_checks_as_a_folder(owner: TestClient) -> None:
    scripted = send_zip(owner, zipped(("SKILL.md", SKILL), ("run.sh", "echo"))).json()
    assert scripted["review"]["scripts"] == ["run.sh"]
    assert [file["path"] for file in scripted["files"]] == ["SKILL.md"]
    assert zip_refused(owner, zipped(("SKILL.md", f"{SKILL}\n!`date`"))) == (
        "trip-planner can't be a Skill, because this file runs code: SKILL.md. qbot has no shell."
    )
    assert zip_refused(owner, zipped(("SKILL.md", SKILL), ("../../evil.md", "x"))) == (
        'The file "../../evil.md" has a name qbot can\'t keep.'
    )
    assert zip_refused(owner, zipped(("SKILL.md", SKILL), ("a.png", b"\x89PNG\x00"))) == (
        'The file "a.png" isn\'t text: a Skill is text only.'
    )
    assert zip_refused(owner, zipped(("notes.md", "x"))) == (
        "No SKILL.md in the upload. Found notes.md."
    )


def test_a_macs_zip_keeps_a_hebrew_file_name(owner: TestClient) -> None:
    # Finder writes the name in UTF-8 and leaves out the flag (0x800) that says so.
    data = bytearray(zipped(("SKILL.md", SKILL), ("ליסבון.md", "# Lisbon")))
    for header, flags in ((b"PK\x03\x04", 6), (b"PK\x01\x02", 8)):
        data[data.rindex(header) + flags + 1] &= ~0x08

    reviewed = send_zip(owner, bytes(data)).json()

    assert [file["path"] for file in reviewed["files"]] == ["SKILL.md", "ליסבון.md"]


def test_a_file_that_isnt_a_zip_qbot_reads_is_refused(owner: TestClient) -> None:
    whole = zipped(("SKILL.md", SKILL * 50))
    broken = bytearray(whole)
    broken[60:70] = b"\xff" * 10
    for data in (b"", b"not a zip", whole[:-30], bytes(broken)):
        assert zip_refused(owner, data) == unzip.UNREADABLE
    # bzip2 and LZMA can't be unpacked in bounded steps.
    for method in (zipfile.ZIP_BZIP2, zipfile.ZIP_LZMA):
        assert zip_refused(owner, zipped(("SKILL.md", SKILL), method=method)) == unzip.UNREADABLE
    response = owner.post("/api/skills/review-zip", json={"data": "%%%"})
    assert (response.status_code, response.json()["detail"]) == (400, unzip.UNREADABLE)


def test_a_zip_with_a_password_or_a_link_is_refused(owner: TestClient) -> None:
    locked = bytearray(zipped(("SKILL.md", SKILL)))
    locked[locked.index(b"PK\x01\x02") + 8] |= 0x1
    assert zip_refused(owner, bytes(locked)) == unzip.LOCKED

    link = zipfile.ZipInfo("secrets.md")
    link.external_attr = (stat.S_IFLNK | 0o777) << 16
    assert zip_refused(owner, zipped(("SKILL.md", SKILL), (link, "/etc/passwd"))) == (
        "The zip has a link in it: a Skill is text files only."
    )


def test_a_zip_is_capped_by_what_it_unpacks_to(owner: TestClient) -> None:
    bomb = zipped(("SKILL.md", SKILL), ("big.md", b"0" * (50 * 1024 * 1024)))
    assert len(bomb) < 100_000
    assert zip_refused(owner, bomb) == unzip.TOO_LARGE
    # Many files that are each small enough count together.
    parts = [(f"r/{index}.md", b"0" * (1024 * 1024)) for index in range(3)]
    assert zip_refused(owner, zipped(("SKILL.md", SKILL), *parts)) == unzip.TOO_LARGE
    # Within the zip's room, but over a Skill's own cap.
    assert zip_refused(owner, zipped(("SKILL.md", SKILL), parts[0])) == (
        "The Skill is 1.0 MB; a Skill may be at most 1 MB."
    )
    many = [(f"r/{index}.md", "x") for index in range(400)]
    assert zip_refused(owner, zipped(("SKILL.md", SKILL), *many)) == unzip.TOO_MANY


def test_a_zip_over_the_upload_cap_is_refused_unread(
    owner: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    def never(*_: object) -> None:
        raise AssertionError("the zip was opened")

    monkeypatch.setattr(unzip.zipfile, "ZipFile", never)
    assert zip_refused(owner, b"0" * (unzip.MAX_ZIP_BYTES + 1)) == unzip.TOO_LARGE


# The Skills in the repo that the Owner can add on the Skills page (docs/skills/<name>/SKILL.md).
EXAMPLE_SKILLS = Path(__file__).parents[1] / "docs" / "skills"


def test_the_owner_can_add_the_brief_skill_as_it_is_in_the_repo(owner: TestClient) -> None:
    entry = ("SKILL.md", (EXAMPLE_SKILLS / "brief" / "SKILL.md").read_text())

    assert listed(owner) == []  # In the repo is not in the library: only the Owner adds it.
    assert review(owner, entry)["scripts"] == []
    added = add(owner, entry)

    assert (added["name"], added["enabled"]) == ("brief", True)
    # The model picks Skills by their descriptions, and the Owner's request says "digest".
    assert "digest" in added["description"]
