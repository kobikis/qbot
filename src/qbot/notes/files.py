"""Attachments: which files qbot takes, how it checks them, and where their bytes live.

An Attachment is an image, audio or video file of at most 25 MB, whose leading bytes must be those
of the type it says it is, so nothing is taken on its claimed type alone. Its bytes are a file,
`<data dir>/attachments/<id>`, readable by the Owner's user only, written whole and renamed into
place (atomic), before the row naming it, and removed after the row goes: an interrupted save may
leave a file nothing names, never a Note naming no file.
"""

import os
import re
import sqlite3
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Literal

type Kind = Literal["image", "audio", "video"]

MAX_BYTES = 25 * 1024 * 1024
MAX_NAME = 255

TYPES: dict[str, Kind] = {
    "image/png": "image",
    "image/jpeg": "image",
    "image/gif": "image",
    "image/webp": "image",
    "audio/mpeg": "audio",
    "audio/mp4": "audio",
    "audio/wav": "audio",
    "audio/ogg": "audio",
    "video/mp4": "video",
    "video/webm": "video",
    "video/quicktime": "video",
}


def _at(data: bytes, offset: int, expected: bytes) -> bool:
    return data[offset : offset + len(expected)] == expected


def _iso_media(data: bytes) -> bool:
    return _at(data, 4, b"ftyp")


_LEADING_BYTES: dict[str, Callable[[bytes], bool]] = {
    "image/png": lambda d: _at(d, 0, b"\x89PNG\r\n\x1a\n"),
    "image/jpeg": lambda d: _at(d, 0, b"\xff\xd8\xff"),
    "image/gif": lambda d: _at(d, 0, b"GIF87a") or _at(d, 0, b"GIF89a"),
    "image/webp": lambda d: _at(d, 0, b"RIFF") and _at(d, 8, b"WEBP"),
    # An ID3 tag, or straight into an MPEG audio frame's sync bits.
    "audio/mpeg": lambda d: _at(d, 0, b"ID3") or (len(d) >= 2 and d[0] == 0xFF and d[1] >= 0xE0),
    "audio/mp4": _iso_media,
    "audio/wav": lambda d: _at(d, 0, b"RIFF") and _at(d, 8, b"WAVE"),
    "audio/ogg": lambda d: _at(d, 0, b"OggS"),
    "video/mp4": _iso_media,
    "video/webm": lambda d: _at(d, 0, b"\x1a\x45\xdf\xa3"),
    # Older QuickTime files start straight with a movie atom.
    "video/quicktime": lambda d: _iso_media(d) or any(_at(d, 4, a) for a in (b"moov", b"mdat")),
}

_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f\u200b-\u200f\u2028-\u202e\u2066-\u2069]")


def plain_name(name: str) -> str:
    """A file name with each line break or control character made a space, and no folders, so a
    name can't pose as lines of a prompt or as a path."""
    return _CONTROL.sub(" ", name.replace("\\", "/").rsplit("/", 1)[-1]).strip()


def type_problem(name: str, mime_type: str, size: int) -> str | None:
    """Why a file of this name, type and size can't be an Attachment, or None."""
    if not name:
        return "A file needs a name."
    if len(name) > MAX_NAME:
        return (
            f"{name[:40]}… has too long a name: an Attachment's name can be at most "
            f"{MAX_NAME} characters."
        )
    if size > MAX_BYTES:
        return f"{name} is too large: an Attachment can be at most 25 MB."
    if mime_type not in TYPES:
        return (
            f"{name} is an unsupported type ({mime_type or 'unknown'}). "
            f"Accepted types: {', '.join(TYPES)}."
        )
    return None


def problem(name: str, mime_type: str, data: bytes) -> str | None:
    """Why this file can't be an Attachment (its name, size, type, or contents), or None."""
    refusal = type_problem(name, mime_type, len(data))
    if refusal is not None:
        return refusal
    if not _LEADING_BYTES[mime_type](data):
        return f"{name} isn't a {mime_type} file: its contents don't match that type."
    return None


_ID = re.compile(r"^[0-9a-f]{32}$")


class AttachmentFiles:
    """The folder of Attachment bytes, one file per Attachment id."""

    def __init__(self, data_dir: Path) -> None:
        self.root = data_dir / "attachments"

    @classmethod
    def beside(cls, db: sqlite3.Connection) -> AttachmentFiles:
        """The folder beside the database `db` is connected to (the data dir): how a gateway
        tool, which gets only a connection, finds the files."""
        row = db.execute("PRAGMA database_list").fetchone()
        return cls(Path(row["file"] if isinstance(row, sqlite3.Row) else row[2]).parent)

    def path(self, attachment_id: str) -> Path:
        if not _ID.match(attachment_id):
            raise ValueError("Not an Attachment id.")
        return self.root / attachment_id

    def write(self, attachment_id: str, data: bytes) -> None:
        """Writes the file whole, then renames it into place, so it is never seen half-written."""
        target = self.path(attachment_id)
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        handle, temporary = tempfile.mkstemp(dir=self.root, prefix=".new-")
        try:
            with os.fdopen(handle, "wb") as file:
                file.write(data)
                file.flush()
                os.fsync(file.fileno())
            os.chmod(temporary, 0o600)
            os.replace(temporary, target)
        except BaseException:
            Path(temporary).unlink(missing_ok=True)
            raise

    def read(self, attachment_id: str) -> bytes:
        return self.path(attachment_id).read_bytes()

    def remove(self, attachment_id: str) -> None:
        self.path(attachment_id).unlink(missing_ok=True)
