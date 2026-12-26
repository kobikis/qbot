"""Files on a chat message (Attachments, qbot#9): checked here, handed to that Task's agent, and
never kept. At most 10 files a message, 25 MB together (software-factory ADR-0022), each one an
image, audio or video file whose contents match its type (`qbot.notes.files`)."""

import base64
import binascii
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Annotated

from fastapi import HTTPException
from pydantic import BaseModel, Field

from qbot.agent.protocol import MessageFile
from qbot.notes.files import MAX_BYTES, TYPES, plain_name, problem

MAX_FILES = 10
TOO_MANY = f"A message can carry at most {MAX_FILES} files."
TOO_LARGE = "The files on one message can be at most 25 MB together."
# The largest image the model takes (the Anthropic API's limit).
MAX_IMAGE_BYTES = 5 * 1024 * 1024


class SentFile(BaseModel):
    """A file as the chat sends it: its bytes as base64."""

    name: Annotated[str, Field(max_length=1000)]
    mimeType: Annotated[str, Field(max_length=200)]
    data: str = Field(repr=False)


class FilesRefused(Exception):
    """Why a message's files can't go to its Task, in the Owner's words, and the HTTP status that
    says so."""

    def __init__(self, status: int, words: str) -> None:
        super().__init__(words)
        self.status = status
        self.words = words


@dataclass(frozen=True)
class FileBytes:
    """A file on a message, read."""

    name: str
    mime_type: str
    data: bytes


def decoded(sent: Sequence[SentFile]) -> list[FileBytes]:
    """The files the web chat sent, read. Raises an HTTPException in words if they are too many,
    too large together, or one is unreadable."""
    if len(sent) > MAX_FILES:
        raise HTTPException(422, TOO_MANY)
    if sum(len(f.data) for f in sent) > (MAX_BYTES * 4 // 3) + 4 * MAX_FILES:
        raise HTTPException(413, TOO_LARGE)
    files: list[FileBytes] = []
    for item in sent:
        try:
            data = base64.b64decode(item.data, validate=True)
        except binascii.Error, ValueError:
            raise HTTPException(
                422, f"{plain_name(item.name) or 'A file'} couldn't be read: send it again."
            ) from None
        files.append(FileBytes(item.name, item.mimeType, data))
    return files


def checked_files(sent: Sequence[FileBytes]) -> list[MessageFile]:
    """The files checked, as the agent gets them. Raises `FilesRefused` if one can't go: too
    many, too large together, or not a file a message takes."""
    if len(sent) > MAX_FILES:
        raise FilesRefused(422, TOO_MANY)
    files: list[MessageFile] = []
    total = 0
    for item in sent:
        name, data = plain_name(item.name), item.data
        total += len(data)
        if total > MAX_BYTES:
            raise FilesRefused(413, TOO_LARGE)
        refusal = problem(name, item.mime_type, data)
        if refusal is not None:
            raise FilesRefused(415, refusal)
        kind = TYPES[item.mime_type]
        if kind == "image" and len(data) > MAX_IMAGE_BYTES:
            raise FilesRefused(
                413,
                f"{name} is too large for qbot to see: an image on a message can be at most 5 MB.",
            )
        files.append(
            MessageFile(
                name=name,
                kind=kind,
                mime_type=item.mime_type,
                base64=base64.b64encode(data).decode() if kind == "image" else None,
            )
        )
    return files
