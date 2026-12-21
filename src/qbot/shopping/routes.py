"""Settings → Shopping's API (qbot#49):

- `GET /api/shopping`: whether the SerpApi key is saved, and the grocery prices: on or off, and
  each chain's store, item count, last update and any problem.
- `POST /api/shopping/serpapi/check`: asks SerpApi which plan the saved key is on and how many
  searches are left (the key itself is saved in Settings → Secrets, as `serpapi-api-key`).
- `PUT /api/shopping/groceries {on}`: turns the chains' prices on (fetched at once, in the
  background, then daily) or off (every price deleted).
- `POST /api/shopping/groceries/refresh`: fetches every chain again now, in the background.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict

from qbot.db import Database
from qbot.deps import get_database
from qbot.shopping import groceries
from qbot.shopping.serpapi import KEY_SECRET, SerpApiProblem
from qbot.shopping.service import Shopping

router = APIRouter(prefix="/shopping")

DatabaseDep = Annotated[Database, Depends(get_database)]


def _shopping(request: Request) -> Shopping:
    return request.app.state.shopping


ShoppingDep = Annotated[Shopping, Depends(_shopping)]


class ChainView(BaseModel):
    id: str
    name: str
    storeName: str | None
    items: int
    updatedAt: str | None
    problem: str | None


class GroceriesView(BaseModel):
    on: bool
    chains: list[ChainView]


class ShoppingView(BaseModel):
    serpapiSaved: bool
    groceries: GroceriesView


class AccountView(BaseModel):
    plan: str
    searchesLeft: int | None


class GroceriesOn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    on: bool


def _view(database: Database) -> ShoppingView:
    with database.read() as db:
        saved = db.execute("SELECT 1 FROM secrets WHERE name = ?", (KEY_SECRET,)).fetchone()
        on = groceries.is_on(db)
        chains = groceries.states(db)
    return ShoppingView(
        serpapiSaved=saved is not None,
        groceries=GroceriesView(
            on=on,
            chains=[
                ChainView(
                    id=c.id,
                    name=c.name,
                    storeName=c.store_name,
                    items=c.items,
                    updatedAt=c.updated_at,
                    problem=c.problem,
                )
                for c in chains
            ],
        ),
    )


@router.get("")
async def shopping_view(database: DatabaseDep) -> ShoppingView:
    return _view(database)


@router.post("/serpapi/check")
async def check_serpapi(shopping: ShoppingDep) -> AccountView:
    try:
        account = await shopping.serpapi.account()
    except SerpApiProblem as problem:
        raise HTTPException(status_code=422, detail=problem.words) from None
    return AccountView(plan=account.plan, searchesLeft=account.searches_left)


@router.put("/groceries")
async def set_groceries(
    body: GroceriesOn, database: DatabaseDep, shopping: ShoppingDep
) -> ShoppingView:
    async with database.transaction() as db:
        if body.on:
            groceries.turn_on(db)
        else:
            groceries.turn_off(db)
    if body.on:
        shopping.start_refresh()
    return _view(database)


@router.post("/groceries/refresh", status_code=202)
async def refresh_groceries(database: DatabaseDep, shopping: ShoppingDep) -> ShoppingView:
    with database.read() as db:
        if not groceries.is_on(db):
            raise HTTPException(status_code=409, detail="Turn grocery prices on first.")
    shopping.start_refresh(force=True)
    return _view(database)
