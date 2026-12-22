"""Settings → Browser: the one switch that lets Tasks use the Browser (ADR-0007)."""

from fastapi import APIRouter
from pydantic import BaseModel

from qbot.browser import store
from qbot.deps import ClockDep, DbDep

router = APIRouter(prefix="/browser")


class BrowserSetting(BaseModel):
    enabled: bool


@router.get("")
def setting(db: DbDep) -> BrowserSetting:
    return BrowserSetting(enabled=store.enabled(db))


@router.put("")
def change(body: BrowserSetting, db: DbDep, clock: ClockDep) -> BrowserSetting:
    store.set_enabled(db, clock(), body.enabled)
    return BrowserSetting(enabled=store.enabled(db))
