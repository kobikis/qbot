"""Settings → Memory's Reply examples (qbot#61): what the Owner changed in qbot's Replies before
Send, newest first; forget one or all. Memory's pause keeps new ones from being kept."""

from typing import Annotated

from fastapi import APIRouter, HTTPException, Path, Response
from pydantic import BaseModel

from qbot.deps import DbDep
from qbot.memory.store import paused
from qbot.replies import examples

router = APIRouter(prefix="/replies")


class ExampleView(BaseModel):
    id: str
    to: str
    subject: str
    draft: str
    sent: str
    keptAt: str


class ExamplesView(BaseModel):
    examples: list[ExampleView]
    # Memory's pause: while it is on, no new example is kept.
    paused: bool


class Forgotten(BaseModel):
    forgotten: int


@router.get("/examples")
def listing(db: DbDep) -> ExamplesView:
    return ExamplesView(
        examples=[
            ExampleView(
                id=e.id, to=e.to, subject=e.subject, draft=e.draft, sent=e.sent, keptAt=e.kept_at
            )
            for e in examples.listing(db)
        ],
        paused=paused(db),
    )


@router.delete("/examples/{example_id}", status_code=204)
def forget(example_id: Annotated[str, Path(max_length=64)], db: DbDep) -> Response:
    try:
        examples.forget(db, example_id)
    except examples.NotKept as missing:
        raise HTTPException(status_code=404, detail=str(missing)) from None
    return Response(status_code=204)


@router.delete("/examples")
def forget_all(db: DbDep) -> Forgotten:
    return Forgotten(forgotten=examples.forget_all(db))
