"""The Skill library on the Skills page (qbot#15): add (a folder or a SKILL.md, reviewed first),
enable, disable and remove. Each Skill is fixed at its content hash; its files are checked
strictly, since qbot has no shell. Ported from software-factory's Skill Library (#128, #139)."""

from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from qbot.settings import Settings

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


def test_nothing_in_a_skill_may_run_since_qbot_has_no_shell(owner: TestClient) -> None:
    assert refused(owner, ("SKILL.md", SKILL), ("scripts/fetch.py", "print(1)")) == (
        "trip-planner can't be a Skill, because this file runs code: scripts/fetch.py. "
        "qbot has no shell."
    )
    assert refused(owner, ("SKILL.md", SKILL), ("fetch", "#!/bin/sh\necho")) == (
        "trip-planner can't be a Skill, because this file runs code: fetch. qbot has no shell."
    )
    assert refused(owner, ("SKILL.md", f"{SKILL}\n\nToday is !`date`.")) == (
        "trip-planner can't be a Skill, because this file runs code: SKILL.md. "
        "qbot has no shell."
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
