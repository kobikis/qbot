"""Files on a chat message (Attachments, qbot#9): checked here, handed to that Task's agent, and
never kept. At most 10 files a message, 25 MB together (software-factory ADR-0022), each one an
image, audio or video file whose contents match its type (`qbot.notes.files`)."""

import base64
import binascii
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


def message_files(sent: list[SentFile]) -> list[MessageFile]:
    """The files checked, as the agent gets them. Raises an HTTPException in words if one can't
    go: too many, too large together, unreadable, or not a file a message takes."""
    if len(sent) > MAX_FILES:
        raise HTTPException(422, TOO_MANY)
    if sum(len(f.data) for f in sent) > (MAX_BYTES * 4 // 3) + 4 * MAX_FILES:
        raise HTTPException(413, TOO_LARGE)
    files: list[MessageFile] = []
    total = 0
    for item in sent:
        name = plain_name(item.name)
        try:
            data = base64.b64decode(item.data, validate=True)
        except binascii.Error, ValueError:
            raise HTTPException(
                422, f"{name or 'A file'} couldn't be read: send it again."
            ) from None
        total += len(data)
        if total > MAX_BYTES:
            raise HTTPException(413, TOO_LARGE)
        refusal = problem(name, item.mimeType, data)
        if refusal is not None:
            raise HTTPException(415, refusal)
        kind = TYPES[item.mimeType]
        if kind == "image" and len(data) > MAX_IMAGE_BYTES:
            raise HTTPException(
                413,
                f"{name} is too large for qbot to see: an image on a message can be at most 5 MB.",
            )
        files.append(
            MessageFile(
                name=name,
                kind=kind,
                mime_type=item.mimeType,
                base64=base64.b64encode(data).decode() if kind == "image" else None,
            )
        )
    return files
