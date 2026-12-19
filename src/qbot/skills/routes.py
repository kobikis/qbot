"""The Skills page's API (the Owner's session only): the library, Save as skill, and the offers
under a Schedule's answers."""

from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field

from qbot.db import Database
from qbot.deps import ClockDep, timestamp
from qbot.skills import library
from qbot.skills.library import MAX_BYTES, MAX_FILES, MAX_PATH, Review, SkillFile, SkillView

router = APIRouter(prefix="/skills")


def _database(request: Request) -> Database:
    return request.app.state.database


def _root(request: Request) -> Path:
    return library.library_root(request.app.state.settings.data_dir)


DatabaseDep = Annotated[Database, Depends(_database)]
RootDep = Annotated[Path, Depends(_root)]


class UploadedFile(BaseModel):
    path: Annotated[str, Field(max_length=MAX_PATH * 2)]
    text: Annotated[str, Field(max_length=MAX_BYTES + 1)]


class Upload(BaseModel):
    files: Annotated[list[UploadedFile], Field(min_length=1, max_length=MAX_FILES * 2)]


class AddSkill(Upload):
    version: Annotated[str, Field(min_length=1, max_length=64)]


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
            return library.check_files(db, _files(body)).review
    except library.SkillRefused as refused:
        raise _refused(refused) from None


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
