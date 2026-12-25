"""The agent's Note tools: `search_notes` reads the Owner's Notes (ADR-0002), `propose_notes`
proposes new ones (qbot#70).

**search_notes**

It returns the best matches as text, with each image Attachment as image content for the model;
audio and video come back as name and caption only. Reading a Note is a private read (ADR-0004).

A List (qbot#10) comes back as "<name> (a list)", its entries as `key: value` lines and its items
as `- [ ]` / `- [x]` lines. One holding items the agent added (whose words may come from mail or
a web page) marks the Task as having read external content before the model gets it.

**propose_notes**

A Note counts as the Owner's own words, so the agent never adds or changes one: it proposes them,
and they exist only once the Owner taps Save. One Proposal holds up to 10 Notes, so sorting a long
message costs one tap, and the Inbox shows them whole: more text than fits there is refused, or
the Owner would approve words they can't see. It never touches a Note that exists, and files on
the message don't go with a proposed Note. It isn't a private read: all it can say of the Notes
there are is that one holds exactly the words the agent gave.
"""

import base64
import sqlite3
from typing import Annotated

from pydantic import Field

from qbot.deps import timestamp
from qbot.gateway.tools import (
    GatewayTool,
    NotProposable,
    ProposalKind,
    ProposalText,
    ToolContext,
    ToolImage,
    ToolInput,
    ToolResult,
)
from qbot.lists.items import EXTERNAL_LIST, EntryItem, ListItem, PlainItem
from qbot.notes.files import AttachmentFiles
from qbot.notes.store import MAX_TITLE, Attachment, Note, add, find, has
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


NOTES_PER_PROPOSAL = 10
# All the titles and texts of one Proposal, so the Inbox shows it whole (`DETAIL_LIMIT` in
# `qbot.inbox.store`).
PROPOSED_CHARS = 20_000

PROPOSE_DESCRIPTION = (
    "Propose saving new Notes for the Owner: ideas, thoughts, links and details worth keeping, "
    "when they ask you to note or keep something, or tell you several things at once. The Owner "
    "decides in the Inbox; nothing is saved unless they tap Save. Put every Note of the request "
    f"in one call (at most {NOTES_PER_PROPOSAL}, {PROPOSED_CHARS:,} characters together), one "
    "subject a Note, each with a short title that will find it again. The text is Markdown. A "
    "Note counts as the Owner's own words: keep to what they said, in their language, and add "
    "nothing of your own. Something they must do is a to-do, not a Note. This only makes new "
    "Notes, never changes one, and can't keep a file: the Owner adds files on the Notes page."
)


class ProposedNote(ToolInput):
    title: Annotated[str, Field(min_length=1, max_length=MAX_TITLE)]
    text: Annotated[str, Field(min_length=1, max_length=PROPOSED_CHARS)]


class ProposeNotes(ToolInput):
    notes: Annotated[list[ProposedNote], Field(min_length=1, max_length=NOTES_PER_PROPOSAL)]


def _proposed(args: ProposeNotes) -> list[tuple[str, str]]:
    """The Notes' titles and texts as they are shown and saved, each once."""
    return list(
        dict.fromkeys(
            (_one_line(n.title.replace("\x00", "")), n.text.replace("\x00", "").strip())
            for n in args.notes
        )
    )


def _named(notes: list[tuple[str, str]]) -> str:
    """ "a Note: Cabin ideas", or "2 Notes: Cabin ideas; Book idea"."""
    count = "a Note" if len(notes) == 1 else f"{len(notes)} Notes"
    return f"{count}: {'; '.join(title for title, _ in notes)}"


def _describe(ctx: ToolContext, args: ProposeNotes) -> ProposalText:
    notes = _proposed(args)
    if any(not title or not text for title, text in notes):
        raise NotProposable("Every Note needs a title and text.")
    if sum(len(title) + len(text) for title, text in notes) > PROPOSED_CHARS:
        raise NotProposable(
            f"The Notes may be at most {PROPOSED_CHARS:,} characters together, so the Owner can "
            "read them whole. Shorten them, or propose them in two calls."
        )
    saved = [title for title, text in notes if has(ctx.db, title, text)]
    if saved:
        raise NotProposable(
            f"Saved in the Owner's Notes already: {'; '.join(saved)}. Propose only the others."
        )
    these = "this" if len(notes) == 1 else "these"
    if len(notes) == 1:
        shown = ["\n".join(notes[0])]
    else:
        shown = [f"{n}. {title}\n{text}" for n, (title, text) in enumerate(notes, start=1)]
    return ProposalText(
        title=f"Save {_named(notes)}",
        detail="\n\n".join(
            [
                *external_reads.proposed_after(ctx.db, ctx.task_id),
                f"qbot would save {these} in your Notes, as your own words:",
                *shown,
            ]
        ),
    )


def _save(ctx: ToolContext, args: ProposeNotes) -> ToolResult:
    # Safe to run twice: a Note with the same words is kept once.
    new = [note for note in _proposed(args) if not has(ctx.db, *note)]
    if not new:
        return ToolResult(text="Those are in the Owner's Notes already.")
    now = timestamp(ctx.clock())
    for title, text in new:
        add(ctx.db, now, title, text)
    words = f"Saved {_named(new)}."
    ctx.add_answer_line(words)
    return ToolResult(text=words)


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
    ),
    GatewayTool(
        name="propose_notes",
        description=PROPOSE_DESCRIPTION,
        step="Proposing Notes",
        input=ProposeNotes,
        run=_save,
        # As many as one Task may propose (qbot.inbox), so an approved one is never refused.
        max_calls_per_task=5,
        proposal=ProposalKind(id="note", label="Note", describe=_describe, approve="Save"),
    ),
]
