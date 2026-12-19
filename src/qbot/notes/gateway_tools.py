"""search_notes: how the agent reads the Owner's Notes (ADR-0002), and its only Note tool.

It returns the best matches as text, with each image Attachment as image content for the model;
audio and video come back as name and caption only. Reading a Note is a private read (ADR-0004).
The agent never adds or changes a Note: only the Owner does (software-factory ADR-0021).
"""

import base64
from typing import Annotated

from pydantic import Field

from qbot.gateway.tools import GatewayTool, ToolContext, ToolImage, ToolInput, ToolResult
from qbot.notes.files import AttachmentFiles
from qbot.notes.store import Attachment, Note, find

MAX_LIMIT = 10
MAX_IMAGES = 8
# The Anthropic API's largest image.
MAX_IMAGE_BYTES = 5 * 1024 * 1024
MAX_NOTE_TEXT = 4000

DESCRIPTION = (
    "Search the Notes the Owner saved for you: their titles, text, and their Attachments' "
    "captions and file names. Use it whenever the request may depend on something the Owner "
    "keeps (a code, a number, a plan, a photo, a document). Search with a few distinctive "
    "words; Hebrew words match without their prefix letters and English plurals match their "
    "singular. Images come back as images. Of audio and video you get only the file's name and "
    "caption."
)


class SearchNotes(ToolInput):
    query: Annotated[str, Field(min_length=1, max_length=200)]
    limit: Annotated[int, Field(ge=1, le=MAX_LIMIT)] = 5


def _one_line(text: str) -> str:
    return " ".join(text.split())


class _Images:
    def __init__(self, files: AttachmentFiles) -> None:
        self._files = files
        self.shown: list[ToolImage] = []

    def line(self, attachment: Attachment) -> str:
        name = _one_line(attachment.name)
        caption = f": {_one_line(attachment.caption)}" if attachment.caption else ""
        if attachment.kind == "audio":
            return f"- {name} (audio, which you can't hear: only its name and caption){caption}"
        if attachment.kind == "video":
            return f"- {name} (video, which you can't watch: only its name and caption){caption}"
        if attachment.size > MAX_IMAGE_BYTES:
            return f"- {name} (image, not shown: over 5 MB){caption}"
        if len(self.shown) >= MAX_IMAGES:
            return f"- {name} (image, not shown: at most {MAX_IMAGES} images a search){caption}"
        try:
            data = self._files.read(attachment.id)
        except OSError:
            return f"- {name} (image, not shown: its file is missing){caption}"
        self.shown.append(
            ToolImage(mime_type=attachment.mime_type, base64=base64.b64encode(data).decode())
        )
        return f"- {name} (image {len(self.shown)}, below){caption}"


def _section(note: Note, images: _Images) -> str:
    parts = [f"## {_one_line(note.title) or 'Untitled'}\nSaved {note.created_at[:10]}"]
    text = note.text.strip()
    if text:
        if len(text) > MAX_NOTE_TEXT:
            text = text[:MAX_NOTE_TEXT] + "… (the rest of this Note is cut)"
        parts.append(text)
    if note.attachments:
        parts.append("Attachments:\n" + "\n".join(images.line(a) for a in note.attachments))
    return "\n\n".join(parts)


def _search(ctx: ToolContext, args: SearchNotes) -> ToolResult:
    query = _one_line(args.query)
    notes = find(ctx.db, query, args.limit)
    if not notes:
        return ToolResult(text=f"No Notes match “{query}”.")
    images = _Images(AttachmentFiles.beside(ctx.db))
    count = "1 Note matches" if len(notes) == 1 else f"{len(notes)} Notes match"
    head = (
        f"{count} “{query}”, best first. A Note is what the Owner saved for you: their own words."
    )
    sections = [_section(note, images) for note in notes]
    return ToolResult(text="\n\n".join([head, *sections]), images=tuple(images.shown))


tools = [
    GatewayTool(
        name="search_notes",
        description=DESCRIPTION,
        step="Searching your Notes",
        input=SearchNotes,
        run=_search,
        max_calls_per_task=10,
        max_result_chars=60_000,
        private_read=True,
    )
]
