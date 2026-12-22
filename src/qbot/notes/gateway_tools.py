"""search_notes: how the agent reads the Owner's Notes (ADR-0002), and its only Note tool.

It returns the best matches as text, with each image Attachment as image content for the model;
audio and video come back as name and caption only. Reading a Note is a private read (ADR-0004).
The agent never adds or changes a Note: only the Owner does (software-factory ADR-0021).

A List (qbot#10) comes back as "<name> (a list)", its entries as `key: value` lines and its items
as `- [ ]` / `- [x]` lines. One holding items the agent added (whose words may come from mail or
a web page) marks the Task as having read external content before the model gets it.
"""

import base64
import sqlite3
from typing import Annotated

from pydantic import Field

from qbot.gateway.tools import GatewayTool, ToolContext, ToolImage, ToolInput, ToolResult
from qbot.lists.items import EXTERNAL_LIST, EntryItem, ListItem, PlainItem
from qbot.notes.files import AttachmentFiles
from qbot.notes.store import Attachment, Note, find
from qbot.tasks import external_reads

MAX_LIMIT = 10
MAX_IMAGES = 8
# The Anthropic API's largest image.
MAX_IMAGE_BYTES = 5 * 1024 * 1024
MAX_NOTE_TEXT = 4000

DESCRIPTION = (
    "Search the Notes the Owner saved for you: their titles, text, and their Attachments' "
    "captions and file names. Use it when the request refers to something the Owner saved (a "
    'code, a number, a photo, a document, "my notes") or a list of theirs (groceries, packing, '
    "phone numbers: found by its name, an item, a key or a value). Don't search them just in "
    "case: a search that finds a Note closes the Browser and web searches for the rest of the "
    "Task, so do any web research first. Search with a few distinctive words; Hebrew words "
    "match without their prefix letters and English plurals match their singular. Images come "
    "back as images. Of audio and video you get only the file's name and caption."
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


def list_text(items: tuple[ListItem, ...]) -> str:
    """A List as the model reads it: entries as `key: value` lines, then items, ticked or not."""
    entries = [f"{i.key}: {i.value}" for i in items if isinstance(i, EntryItem)]
    plain = [f"- [{'x' if i.done else ' '}] {i.text}" for i in items if isinstance(i, PlainItem)]
    return "\n".join([*entries, *plain]) or "(an empty list)"


def _section(note: Note, images: _Images) -> str:
    title = _one_line(note.title) or "Untitled"
    if note.items is not None:
        return f"## {title} (a list)\nSaved {note.created_at[:10]}\n\n{list_text(note.items)}"
    parts = [f"## {title}\nSaved {note.created_at[:10]}"]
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
        return ToolResult(text=f"No Notes match “{query}”.", found_nothing=True)
    if any(item.by == "agent" for note in notes for item in note.items or ()):
        try:
            external_reads.mark(ctx.db, ctx.task_id, EXTERNAL_LIST, ctx.clock())
        except sqlite3.OperationalError:
            # Not marked, so not read: the model mustn't get the words unmarked.
            return ToolResult(
                text="Couldn't search the Notes just now: try again.", found_nothing=True
            )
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
