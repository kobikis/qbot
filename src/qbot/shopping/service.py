"""The app's shopping (qbot#49), `app.state.shopping`: SerpApi with the Owner's key, and the
chains' price files, fetched on the app's own clock once the Owner turns them on. It runs in the
app, never the agent."""

import asyncio
import logging
from datetime import timedelta

import httpx

from qbot.db import Database
from qbot.deps import Clock
from qbot.secret_store import SecretStore
from qbot.shopping import groceries, price_parse
from qbot.shopping.chains import BY_ID
from qbot.shopping.price_files import PriceFileProblem, PriceFiles
from qbot.shopping.serpapi import SerpApi

log = logging.getLogger("qbot.shopping")

CHECK_EVERY = timedelta(minutes=30)


class Shopping:
    def __init__(
        self,
        database: Database,
        secret_store: SecretStore,
        clock: Clock,
        *,
        serpapi_transport: httpx.AsyncBaseTransport | None = None,
        price_files_transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.database = database
        self.clock = clock
        self.serpapi = SerpApi(secret_store, serpapi_transport)
        self.price_files = PriceFiles(price_files_transport)
        # One refresh at a time: the timer's and Settings → Shopping's Refresh.
        self.refreshing = asyncio.Lock()
        self._background: set[asyncio.Task[None]] = set()

    async def aclose(self) -> None:
        for task in self._background:
            task.cancel()
        await asyncio.gather(*self._background, return_exceptions=True)
        await self.serpapi.aclose()

    def start_refresh(self, force: bool = False) -> None:
        """Refreshes in the background (Settings → Shopping doesn't wait a minute for it)."""
        task = asyncio.get_running_loop().create_task(self.refresh(force))
        self._background.add(task)
        task.add_done_callback(self._background.discard)

    async def settled(self) -> None:
        """Waits for any background refresh (tests)."""
        await asyncio.gather(*self._background, return_exceptions=True)

    async def refresh(self, force: bool = False) -> None:
        """Fetches each chain that is due (every chain when `force`), one after another. A chain
        that fails keeps its last prices and says why in Settings → Shopping."""
        async with self.refreshing:
            with self.database.read() as db:
                due = groceries.due(db, self.clock(), force)
            for chain_id in due:
                await self._fetch(chain_id)

    async def _fetch(self, chain_id: str) -> None:
        chain = BY_ID[chain_id]
        try:
            file = await self.price_files.latest(chain)
            products = await asyncio.to_thread(price_parse.products, file.gzipped)
        except (PriceFileProblem, price_parse.PriceFileUnreadable) as problem:
            log.warning("couldn't fetch %s's prices: %s", chain.name, problem)
            async with self.database.transaction() as db:
                groceries.tried(db, chain_id, self.clock(), str(problem))
            return
        async with self.database.transaction() as db:
            groceries.replace(db, chain_id, self.clock(), file.store, file.store_name, products)
        log.info("kept %d prices for %s", len(products), chain.name)
