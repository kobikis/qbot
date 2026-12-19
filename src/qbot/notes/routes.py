"""The Notes page's API (Owner only, behind the session): list and search, view, create, edit and
delete Notes; add, caption, read and remove their Attachments.

An Attachment is uploaded as the request's raw body, its type in `Content-Type` and its name (and
any caption) in the query string, so no multipart parser is needed; the body is read up to 25 MB
and refused past it.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool

from qbot.db import Database
from qbot.deps import ClockDep, SettingsDep, get_database
from qbot.lists.items import ListItem, PlainItem
from qbot.notes.files import MAX_BYTES, plain_name, type_problem
from qbot.notes.store import Attachment, Note, NoteError, Notes

router = APIRouter(prefix="/notes")

PAGE_LIMIT = 100


def get_notes(
    database: Annotated[Database, Depends(get_database)], settings: SettingsDep, clock: ClockDep
) -> Notes:
    return Notes(database, settings.data_dir, clock)


NotesDep = Annotated[Notes, Depends(get_notes)]


class AttachmentView(BaseModel):
    id: str
    name: str
    kind: str
    mimeType: str
    size: int
    caption: str


class ListItemView(BaseModel):
    """A List's plain item. `addedByQbot`: the agent added it in a Task (its words may come
    from mail or a web page), until the Owner edits it."""

    id: str
    text: str
    done: bool
    addedByQbot: bool


class ListEntryView(BaseModel):
    """A List's `key: value` entry."""

    id: str
    key: str
    value: str
    addedByQbot: bool


class NoteView(BaseModel):
    id: str
    title: str
    text: str
    createdAt: str
    updatedAt: str
    attachments: list[AttachmentView]
    items: list[ListItemView | ListEntryView] | None
    """A List's items, in their order (qbot#10); null for a Note that isn't a List."""


class NotePage(BaseModel):
    notes: list[NoteView]
    total: int


def _attachment_view(attachment: Attachment) -> AttachmentView:
    return AttachmentView(
        id=attachment.id,
        name=attachment.name,
        kind=attachment.kind,
        mimeType=attachment.mime_type,
        size=attachment.size,
        caption=attachment.caption,
    )


def _item_view(item: ListItem) -> ListItemView | ListEntryView:
    by_qbot = item.by == "agent"
    if isinstance(item, PlainItem):
        return ListItemView(id=item.id, text=item.text, done=item.done, addedByQbot=by_qbot)
    return ListEntryView(id=item.id, key=item.key, value=item.value, addedByQbot=by_qbot)


def note_view(note: Note) -> NoteView:
    return NoteView(
        id=note.id,
        title=note.title,
        text=note.text,
        createdAt=note.created_at,
        updatedAt=note.updated_at,
        attachments=[_attachment_view(a) for a in note.attachments],
        items=None if note.items is None else [_item_view(i) for i in note.items],
    )


def _refused(error: NoteError) -> HTTPException:
    return HTTPException(status_code=error.status, detail=error.words)


class NewNote(BaseModel):
    title: str
    text: str = ""


class NoteChange(BaseModel):
    title: str | None = None
    text: str | None = None
    captions: dict[str, str] | None = None


@router.get("")
def page(
    notes: NotesDep,
    search: Annotated[str, Query(max_length=200)] = "",
    limit: Annotated[int, Query(ge=1, le=PAGE_LIMIT)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> NotePage:
    found, total = notes.page(search, limit, offset)
    return NotePage(notes=[note_view(n) for n in found], total=total)


@router.post("", status_code=201)
def create(body: NewNote, notes: NotesDep) -> NoteView:
    try:
        return note_view(notes.create(body.title, body.text))
    except NoteError as error:
        raise _refused(error) from None


@router.get("/{note_id}")
def one(note_id: str, notes: NotesDep) -> NoteView:
    try:
        return note_view(notes.get(note_id))
    except NoteError as error:
        raise _refused(error) from None


@router.patch("/{note_id}")
def change(note_id: str, body: NoteChange, notes: NotesDep) -> NoteView:
    try:
        return note_view(
            notes.update(note_id, title=body.title, text=body.text, captions=body.captions)
        )
    except NoteError as error:
        raise _refused(error) from None


@router.delete("/{note_id}", status_code=204)
def delete(note_id: str, notes: NotesDep) -> Response:
    try:
        notes.delete(note_id)
    except NoteError as error:
        raise _refused(error) from None
    return Response(status_code=204)


async def _body_up_to(request: Request, name: str, limit: int) -> bytes:
    too_large = HTTPException(413, f"{name} is too large: an Attachment can be at most 25 MB.")
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > limit:
        raise too_large
    chunks: list[bytes] = []
    size = 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > limit:
            raise too_large
        chunks.append(chunk)
    return b"".join(chunks)


@router.post("/{note_id}/attachments", status_code=201)
async def attach(
    note_id: str,
    request: Request,
    notes: NotesDep,
    name: Annotated[str, Query(max_length=1000)] = "",
    caption: Annotated[str, Query(max_length=1000)] = "",
) -> NoteView:
    name = plain_name(name)
    mime_type = request.headers.get("content-type", "").split(";")[0].strip().lower()
    refusal = type_problem(name, mime_type, 0)
    if refusal is not None:
        raise HTTPException(422 if not name else 415, refusal)
    data = await _body_up_to(request, name, MAX_BYTES)
    try:
        # Off the event loop: the file write and the lock wait mustn't hold up running Tasks.
        note = await run_in_threadpool(notes.attach, note_id, name, mime_type, data, caption)
        return note_view(note)
    except NoteError as error:
        raise _refused(error) from None


@router.get("/{note_id}/attachments/{attachment_id}")
def read_attachment(note_id: str, attachment_id: str, notes: NotesDep) -> FileResponse:
    try:
        attachment, path = notes.attachment(note_id, attachment_id)
    except NoteError as error:
        raise _refused(error) from None
    return FileResponse(
        path,
        media_type=attachment.mime_type,
        headers={
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "sandbox",
        },
        content_disposition_type="inline",
        filename=attachment.name,
    )


@router.delete("/{note_id}/attachments/{attachment_id}")
def detach(note_id: str, attachment_id: str, notes: NotesDep) -> NoteView:
    try:
        return note_view(notes.detach(note_id, attachment_id))
    except NoteError as error:
        raise _refused(error) from None
