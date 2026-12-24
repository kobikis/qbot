"""The Skill library (GLOSSARY: Skill): the Skills the Owner added, each fixed at its content hash
and switched on or off. Ported from software-factory's Skill Library (#128, #139), the
Assistant's side only.

A Skill's files are in the data dir's `skills/<name>/` folder; its row in `skills` holds its
version (the content hash of the files as added), where it came from and its switch. A Skill whose
files no longer match its version is left out, saying so. Only the Owner adds one: an upload on
the Skills page (reviewed first), or a proposed Skill they approved (`qbot.skills.gateway_tools`).

Every Skill, however it comes, passes the same checks (`check_files`): one SKILL.md with a name
and a description in its front matter, size caps, text only, and nothing that runs (a script
file, a shebang, shell run on load, a code block that looks like a script), since qbot has no
shell. In an upload the Owner reviews, script files are left out instead (`leave_out_scripts`),
and the review names them; the instructions themselves are still refused if they would run.

The agent never sees this folder (ADR-0001, ADR-0002): it lists the enabled Skills and reads their
files through the gateway (`/skills/list`, `/skills/read`), which records each Skill a Task read.
"""

import hashlib
import json
import os
import shutil
import sqlite3
import uuid
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Literal

from pydantic import BaseModel

from qbot.skills.drafts import (
    DESCRIPTION_LIMIT,
    KEBAB,
    NAME_LIMIT,
    NO_SHELL,
    runs_on_load,
    script_block,
    unquote,
)

ENTRY = "SKILL.md"
MAX_FILES = 200
MAX_BYTES = 1024 * 1024
MAX_PATH = 300
# Past this many enabled Skills, the Skills page warns: each one's description is in every
# Task's prompt.
CROWDED = 20

# Extensions of files a Skill would run.
SCRIPT_EXTENSIONS = frozenset(
    {
        *("sh", "bash", "zsh", "fish", "ksh", "csh", "command"),
        *("py", "pyw", "rb", "pl", "pm", "php", "lua", "r", "tcl", "awk"),
        *("js", "mjs", "cjs", "jsx", "ts", "mts", "cts", "tsx"),
        *("ps1", "psm1", "bat", "cmd", "vbs", "applescript", "scpt"),
        *("swift", "go", "rs", "java", "kt", "kts", "groovy", "scala"),
        *("jar", "exe", "dll", "so", "dylib", "wasm", "bin", "app"),
    }
)

CHANGED_ON_DISK = (
    "Its files changed on disk since it was added, so qbot leaves it out. Remove it and add it "
    "again."
)

type Origin = Literal["upload", "proposal"]


class SkillRefused(Exception):
    """Why the library won't take or change a Skill, in the Owner's words."""


class NoSuchSkill(SkillRefused):
    def __init__(self, name: str) -> None:
        super().__init__(f"Skills has no Skill called {name[:NAME_LIMIT]}.")


@dataclass(frozen=True)
class SkillFile:
    path: str
    text: str

    @property
    def size(self) -> int:
        return len(self.text.encode())


class FileInfo(BaseModel):
    path: str
    size: int


class Review(BaseModel):
    """A Skill as it would be added: what the review screen shows."""

    name: str
    description: str
    version: str
    files: list[FileInfo]
    skipped: list[str]
    # Script files left out, since qbot can't run them.
    scripts: list[str]


class SkillView(BaseModel):
    name: str
    description: str
    version: str
    enabled: bool
    origin: Origin
    addedAt: str
    files: list[FileInfo]
    problem: str | None


@dataclass(frozen=True)
class Checked:
    review: Review
    files: list[SkillFile]


def library_root(data_dir: Path) -> Path:
    """The folder that holds the Skills' files, in qbot's data dir."""
    return data_dir / "skills"


def root_of(db: sqlite3.Connection) -> Path:
    """The library's folder, from a connection to the data dir's database (for code that only
    has a connection, such as a gateway tool)."""
    for row in db.execute("PRAGMA database_list").fetchall():
        if row[1] == "main" and row[2]:
            return library_root(Path(row[2]).parent)
    raise RuntimeError("The database has no file, so the Skills have no folder.")


def _kilobytes(size: int) -> str:
    return f"{size / MAX_BYTES:.1f} MB" if size >= MAX_BYTES else f"{-(-size // 1024)} KB"


def _skipped(path: str) -> bool:
    """A dot-file, or one in a dot-folder: the library doesn't keep it."""
    return any(part.startswith(".") for part in path.split("/"))


def _path_problem(path: str) -> bool:
    parts = path.split("/")
    return (
        path == ""
        or len(path) > MAX_PATH
        or path.startswith("/")
        or "\\" in path
        or any(part in ("", ".", "..") for part in parts)
        or any(ord(char) < 32 or ord(char) == 127 for char in path)
    )


def front_matter(text: str) -> dict[str, str]:
    """The `name` and `description` in a SKILL.md's front matter: plain, quoted, or a folded
    (`>`) or literal (`|`) block."""
    lines = text.lstrip("﻿").replace("\r\n", "\n").split("\n")
    if not lines or lines[0].strip() != "---" or "---" not in [line.strip() for line in lines[1:]]:
        return {}
    end = [line.strip() for line in lines].index("---", 1)
    block = lines[1:end]
    fields: dict[str, str] = {}
    index = 0
    while index < len(block):
        line = block[index]
        index += 1
        key, colon, rest = line.partition(":")
        if not colon or not key or key[0].isspace() or not key.replace("-", "_").isidentifier():
            continue
        rest = rest.strip()
        if rest[:1] in (">", "|") and rest[1:].strip() in ("", "-", "+"):
            folded: list[str] = []
            while index < len(block) and (block[index][:1].isspace() or not block[index].strip()):
                folded.append(block[index].strip())
                index += 1
            value = (
                " ".join(part for part in folded if part)
                if rest.startswith(">")
                else "\n".join(folded).strip()
            )
        else:
            value = unquote(rest)
        fields[key.strip()] = value
    return {key: fields[key] for key in ("name", "description", "hooks") if key in fields}


def content_hash(files: list[SkillFile]) -> str:
    """The version a Skill is known by: SHA-256 over each file's path, size and bytes, in path
    order, so the same files give the same hash however they came."""
    digest = hashlib.sha256()
    for file in sorted(files, key=lambda f: f.path):
        data = file.text.encode()
        digest.update(f"{file.path}\0{len(data)}\0".encode())
        digest.update(data)
    return digest.hexdigest()


def _runs_code(file: SkillFile) -> bool:
    name = PurePosixPath(file.path).name
    extension = name.rpartition(".")[2].lower() if "." in name else ""
    if extension in SCRIPT_EXTENSIONS or file.text.startswith("#!"):
        return True
    return name == ENTRY and (runs_on_load(file.text) or "hooks" in front_matter(file.text))


def _listed(paths: list[str], limit: int = 10) -> str:
    shown = ", ".join(paths[:limit])
    return shown if len(paths) <= limit else f"{shown} and {len(paths) - limit} more"


def _taken(db: sqlite3.Connection, name: str) -> bool:
    return db.execute("SELECT 1 FROM skills WHERE name = ?", (name,)).fetchone() is not None


def check_files(
    db: sqlite3.Connection, uploaded: list[SkillFile], *, leave_out_scripts: bool = False
) -> Checked:
    """An upload's files, cut to the folder of its one SKILL.md and checked: the Skill as it
    would be added, or `SkillRefused` with one plain reason. With `leave_out_scripts`, a script
    file beside the SKILL.md is left out and named in the review, not a reason to refuse."""
    seen: set[str] = set()
    for file in uploaded:
        path = file.path.removeprefix("./")
        if _path_problem(path):
            raise SkillRefused(f"The file {json.dumps(file.path)} has a name qbot can't keep.")
        if path in seen:
            raise SkillRefused(f"The upload has {json.dumps(path)} twice.")
        seen.add(path)
    tidied = [SkillFile(file.path.removeprefix("./"), file.text) for file in uploaded]
    kept_paths = [file.path for file in tidied if not _skipped(file.path)]
    entries = [p for p in kept_paths if p == ENTRY or p.endswith(f"/{ENTRY}")]
    if not entries:
        raise SkillRefused(f"No {ENTRY} in the upload. Found {_listed(kept_paths) or 'nothing'}.")
    if len(entries) > 1:
        raise SkillRefused(
            f"Found several {ENTRY} files in the upload: {_listed(entries)}. Upload the folder "
            "of one of them."
        )
    folder = entries[0].removesuffix(ENTRY)
    inside = [
        SkillFile(f.path.removeprefix(folder), f.text) for f in tidied if f.path.startswith(folder)
    ]
    skipped = [f.path for f in tidied if not f.path.startswith(folder)]
    skipped += [f.path for f in inside if _skipped(f.path)]
    files = sorted((f for f in inside if not _skipped(f.path)), key=lambda f: f.path)
    scripts: list[str] = []
    if leave_out_scripts:
        scripts = [f.path for f in files if f.path != ENTRY and _runs_code(f)]
        files = [f for f in files if f.path not in scripts]
    if len(files) > MAX_FILES:
        raise SkillRefused(
            f"The Skill has {len(files)} files; a Skill may have at most {MAX_FILES}."
        )
    size = sum(file.size for file in files)
    if size > MAX_BYTES:
        raise SkillRefused(f"The Skill is {_kilobytes(size)}; a Skill may be at most 1 MB.")
    binary = next((file.path for file in files if "\x00" in file.text), None)
    if binary is not None:
        raise SkillRefused(f"The file {json.dumps(binary)} isn't text: a Skill is text only.")
    entry = next(file for file in files if file.path == ENTRY)
    front = front_matter(entry.text)
    name, description = front.get("name", ""), front.get("description", "")
    if not name:
        raise SkillRefused(f"Its {ENTRY} has no name in its front matter.")
    if not description:
        raise SkillRefused(f"Its {ENTRY} has no description in its front matter.")
    if not KEBAB.match(name) or len(name) > NAME_LIMIT:
        raise SkillRefused(
            f"The name {json.dumps(name, ensure_ascii=False)} isn't one qbot can use: use "
            f"lowercase letters, digits and hyphens, at most {NAME_LIMIT}."
        )
    if len(description) > DESCRIPTION_LIMIT:
        raise SkillRefused(
            f"Its {ENTRY}'s description is {len(description)} characters; at most "
            f"{DESCRIPTION_LIMIT}."
        )
    if _taken(db, name):
        raise SkillRefused(
            f"Skills already has a Skill called {name}. Remove it first, or rename this one in "
            f"its {ENTRY}."
        )
    running = [file.path for file in files if _runs_code(file)]
    if running:
        which = "this file runs" if len(running) == 1 else "these files run"
        raise SkillRefused(
            f"{name} can't be a Skill, because {which} code: {_listed(running)}. {NO_SHELL}."
        )
    for file in files:
        if file.path.lower().endswith(".md"):
            script = script_block(file.text)
            if script is not None:
                raise SkillRefused(
                    f"{file.path} has a code block that looks like a script to run ({script}). "
                    f"A Skill is instructions only: {NO_SHELL}."
                )
    review = Review(
        name=name,
        description=description,
        version=content_hash(files),
        files=[FileInfo(path=file.path, size=file.size) for file in files],
        skipped=skipped,
        scripts=scripts,
    )
    return Checked(review=review, files=files)


def add(
    db: sqlite3.Connection,
    root: Path,
    *,
    files: list[SkillFile],
    now: str,
    origin: Origin,
    reviewed: str | None = None,
    enabled: bool = True,
    leave_out_scripts: bool = False,
) -> SkillView:
    """Checks and adds a Skill: its files to the library's folder, its row (`enabled`) to the
    database. With `reviewed`, only if the files are still the version the Owner reviewed."""
    checked = check_files(db, files, leave_out_scripts=leave_out_scripts)
    review = checked.review
    if reviewed is not None and reviewed != review.version:
        raise SkillRefused(
            f"The upload's content hash is {review.version[:7]}, not the {reviewed[:7]} you "
            "reviewed. Review it again."
        )
    root.mkdir(parents=True, exist_ok=True)
    incoming = root / f".incoming-{uuid.uuid4().hex}"
    try:
        for file in checked.files:
            target = incoming / file.path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(file.text, encoding="utf-8")
        db.execute(
            "INSERT INTO skills (name, description, version, enabled, origin, added_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (review.name, review.description, review.version, int(enabled), origin, now),
        )
        folder = root / review.name
        if folder.exists():  # Left over from a Skill whose row is gone.
            shutil.rmtree(folder)
        os.replace(incoming, folder)
    finally:
        shutil.rmtree(incoming, ignore_errors=True)
    return get(db, root, review.name)


def _on_disk(root: Path, name: str) -> list[SkillFile] | None:
    folder = root / name
    if not folder.is_dir():
        return None
    files: list[SkillFile] = []
    try:
        for path in sorted(folder.rglob("*")):
            relative = path.relative_to(folder).as_posix()
            if path.is_symlink():
                return None
            if path.is_file() and not _skipped(relative):
                files.append(SkillFile(relative, path.read_text(encoding="utf-8")))
    except OSError, UnicodeDecodeError:
        return None
    return files


def _view(root: Path, row: sqlite3.Row) -> SkillView:
    files = _on_disk(root, row["name"])
    intact = files is not None and content_hash(files) == row["version"]
    return SkillView(
        name=row["name"],
        description=row["description"],
        version=row["version"],
        enabled=bool(row["enabled"]),
        origin=row["origin"],
        addedAt=row["added_at"],
        files=[FileInfo(path=f.path, size=f.size) for f in files or []],
        problem=None if intact else CHANGED_ON_DISK,
    )


def get(db: sqlite3.Connection, root: Path, name: str) -> SkillView:
    row = db.execute("SELECT * FROM skills WHERE name = ?", (name,)).fetchone()
    if row is None:
        raise NoSuchSkill(name)
    return _view(root, row)


def listing(db: sqlite3.Connection, root: Path) -> list[SkillView]:
    rows = db.execute("SELECT * FROM skills ORDER BY name").fetchall()
    return [_view(root, row) for row in rows]


def crowded(skills: list[SkillView]) -> int | None:
    """How many Skills are enabled, when more than CROWDED are."""
    count = sum(1 for skill in skills if skill.enabled)
    return count if count > CROWDED else None


def set_enabled(db: sqlite3.Connection, root: Path, name: str, enabled: bool) -> SkillView:
    if db.execute("UPDATE skills SET enabled = ? WHERE name = ?", (int(enabled), name)).rowcount:
        return get(db, root, name)
    raise NoSuchSkill(name)


def remove(db: sqlite3.Connection, root: Path, name: str) -> None:
    if not db.execute("DELETE FROM skills WHERE name = ?", (name,)).rowcount:
        raise NoSuchSkill(name)
    shutil.rmtree(root / name, ignore_errors=True)


# --- What the agent gets, through the gateway ---


class AgentSkill(BaseModel):
    """An enabled Skill as the agent lists it: no file contents, which it reads one by one."""

    name: str
    description: str
    version: str
    files: list[FileInfo]


def for_agent(db: sqlite3.Connection, root: Path) -> list[AgentSkill]:
    """The enabled Skills whose files still match their version."""
    rows = db.execute("SELECT * FROM skills WHERE enabled = 1 ORDER BY name").fetchall()
    skills: list[AgentSkill] = []
    for row in rows:
        view = _view(root, row)
        if view.problem is None:
            skills.append(
                AgentSkill(
                    name=view.name,
                    description=view.description,
                    version=view.version,
                    files=view.files,
                )
            )
    return skills


NOT_GIVEN = "No enabled Skill has that file."


def read_for_agent(
    db: sqlite3.Connection, root: Path, *, task_id: str, name: str, path: str, now: str
) -> str:
    """One file of an enabled, intact Skill, for a Task's agent; records that the Task used the
    Skill. `SkillRefused` (NOT_GIVEN) otherwise."""
    row = db.execute("SELECT * FROM skills WHERE name = ? AND enabled = 1", (name,)).fetchone()
    files = _on_disk(root, name) if row is not None else None
    if row is None or files is None or content_hash(files) != row["version"]:
        raise SkillRefused(NOT_GIVEN)
    found = next((file for file in files if file.path == path), None)
    if found is None:
        raise SkillRefused(NOT_GIVEN)
    db.execute(
        "INSERT INTO skill_uses (task_id, name, version, at) VALUES (?, ?, ?, ?) "
        "ON CONFLICT (task_id, name) DO NOTHING",
        (task_id, name, row["version"], now),
    )
    return found.text


def used(db: sqlite3.Connection, task_ids: list[str]) -> bool:
    """Whether any of these Tasks read a Skill."""
    if not task_ids:
        return False
    marks = ",".join("?" * len(task_ids))
    query = f"SELECT 1 FROM skill_uses WHERE task_id IN ({marks}) LIMIT 1"  # noqa: S608
    return db.execute(query, task_ids).fetchone() is not None
