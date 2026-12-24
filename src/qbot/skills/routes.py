"""The Skills page's API (the Owner's session only): the library, Save as skill, and the offers
under a Schedule's answers."""

import base64
import binascii
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field

from qbot.db import Database
from qbot.deps import ClockDep, timestamp
from qbot.skills import library, proposals
from qbot.skills.library import MAX_BYTES, MAX_FILES, MAX_PATH, Review, SkillFile, SkillView
from qbot.skills.proposals import OfferView
from qbot.skills.unzip import MAX_ZIP_BYTES, TOO_LARGE, UNREADABLE, unzip
from qbot.tasks.service import TaskService, TaskView

router = APIRouter(prefix="/skills")


def _database(request: Request) -> Database:
    return request.app.state.database


def _root(request: Request) -> Path:
    return library.library_root(request.app.state.settings.data_dir)


def _tasks(request: Request) -> TaskService:
    return request.app.state.tasks


DatabaseDep = Annotated[Database, Depends(_database)]
RootDep = Annotated[Path, Depends(_root)]
TasksDep = Annotated[TaskService, Depends(_tasks)]


class UploadedFile(BaseModel):
    path: Annotated[str, Field(max_length=MAX_PATH * 2)]
    text: Annotated[str, Field(max_length=MAX_BYTES + 1)]


class Upload(BaseModel):
    files: Annotated[list[UploadedFile], Field(min_length=1, max_length=MAX_FILES * 2)]


class AddSkill(Upload):
    version: Annotated[str, Field(min_length=1, max_length=64)]


class ZipUpload(BaseModel):
    """A zipped Skill: its bytes as base64."""

    data: str = Field(repr=False)


class ZipReview(BaseModel):
    """A zipped Skill, checked: the review, and the files it keeps, which Add sends back."""

    review: Review
    files: list[UploadedFile]


class Switch(BaseModel):
    enabled: bool


class SkillsView(BaseModel):
    skills: list[SkillView]
    # How many are enabled, when more than the page warns about.
    crowded: int | None


def _files(upload: Upload) -> list[SkillFile]:
    return [SkillFile(path=file.path, text=file.text) for file in upload.files]


def _refused(error: library.SkillRefused) -> HTTPException:
    status = 404 if isinstance(error, library.NoSuchSkill) else 400
    return HTTPException(status_code=status, detail=str(error))


@router.get("")
def skills(database: DatabaseDep, root: RootDep) -> SkillsView:
    with database.connect() as db:
        listed = library.listing(db, root)
    return SkillsView(skills=listed, crowded=library.crowded(listed))


@router.post("/review")
def review(body: Upload, database: DatabaseDep) -> Review:
    """Checks an upload without saving anything: what the review screen shows."""
    try:
        with database.connect() as db:
            return library.check_files(db, _files(body), leave_out_scripts=True).review
    except library.SkillRefused as refused:
        raise _refused(refused) from None


@router.post("/review-zip")
def review_zip(body: ZipUpload, database: DatabaseDep) -> ZipReview:
    """Unpacks and checks a zipped Skill without saving anything."""
    try:
        if len(body.data) > MAX_ZIP_BYTES * 4 // 3 + 4:
            raise library.SkillRefused(TOO_LARGE)
        try:
            data = base64.b64decode(body.data, validate=True)
        except binascii.Error, ValueError:
            raise library.SkillRefused(UNREADABLE) from None
        files = unzip(data)
        with database.connect() as db:
            checked = library.check_files(db, files, leave_out_scripts=True)
    except library.SkillRefused as refused:
        raise _refused(refused) from None
    return ZipReview(
        review=checked.review,
        files=[UploadedFile(path=file.path, text=file.text) for file in checked.files],
    )


@router.post("", status_code=201)
def add(body: AddSkill, database: DatabaseDep, root: RootDep, clock: ClockDep) -> SkillView:
    try:
        with database.connect() as db:
            return library.add(
                db,
                root,
                files=_files(body),
                now=timestamp(clock()),
                origin="upload",
                reviewed=body.version,
                leave_out_scripts=True,
            )
    except library.SkillRefused as refused:
        raise _refused(refused) from None


@router.put("/{name}/enabled")
def enabled(name: str, body: Switch, database: DatabaseDep, root: RootDep) -> SkillView:
    try:
        with database.connect() as db:
            return library.set_enabled(db, root, name, body.enabled)
    except library.SkillRefused as refused:
        raise _refused(refused) from None


@router.delete("/{name}", status_code=204)
def remove(name: str, database: DatabaseDep, root: RootDep) -> Response:
    try:
        with database.connect() as db:
            library.remove(db, root, name)
    except library.SkillRefused as refused:
        raise _refused(refused) from None
    return Response(status_code=204)


# --- Save as skill, and the offers under a Schedule's answers ---


class Save(BaseModel):
    taskId: Annotated[str, Field(max_length=64)]
    name: Annotated[str | None, Field(max_length=200)] = None


class ChatView(BaseModel):
    """What the Chat page shows under answers: the offers, and which Tasks draft a Skill (no
    Save as skill under those)."""

    offers: list[OfferView]
    drafts: list[str]


class DecidedView(BaseModel):
    offer: OfferView
    # The drafting Task that Draft it started.
    task: TaskView | None


@router.post("/save", status_code=201)
async def save(body: Save, database: DatabaseDep, tasks: TasksDep) -> TaskView:
    try:
        return await proposals.save_as_skill(database, tasks, task_id=body.taskId, name=body.name)
    except proposals.SaveRefused as refused:
        raise HTTPException(status_code=400, detail=str(refused)) from None


@router.get("/chat")
def chat(database: DatabaseDep) -> ChatView:
    with database.connect() as db:
        return ChatView(offers=proposals.offers(db), drafts=proposals.drafting_tasks(db))


async def _decide(
    offer_id: str, accept: bool, database: Database, tasks: TaskService, clock: ClockDep
) -> DecidedView:
    try:
        decided = await proposals.decide_offer(database, tasks, clock(), offer_id, accept=accept)
    except proposals.OfferRefused as refused:
        raise HTTPException(status_code=refused.status, detail=str(refused)) from None
    return DecidedView(offer=decided.offer, task=decided.task)


@router.post("/offers/{offer_id}/accept")
async def accept(
    offer_id: str, database: DatabaseDep, tasks: TasksDep, clock: ClockDep
) -> DecidedView:
    return await _decide(offer_id, True, database, tasks, clock)


@router.post("/offers/{offer_id}/decline")
async def decline(
    offer_id: str, database: DatabaseDep, tasks: TasksDep, clock: ClockDep
) -> DecidedView:
    return await _decide(offer_id, False, database, tasks, clock)
