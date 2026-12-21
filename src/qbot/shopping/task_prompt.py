"""What every Task is told about shopping (qbot#49): when the Owner wants the cheapest of
something, qbot chooses the sellers, searches, ranks what it found with the app's tools and gives
links, and never buys, books or pays. It says which sources are set up, so the agent doesn't try
one that isn't."""

import sqlite3

from qbot.shopping import groceries
from qbot.shopping.serpapi import KEY_SECRET

PROMPT = (
    "When the Owner wants to buy, book or price something (groceries, a product, flights, "
    "hotels, car hire, a whole trip), choose the sellers yourself: never ask the Owner which "
    "store. Search, then answer with the 5 cheapest of each part, cheapest first: "
    "price_basket's table for groceries, compare_offers' tables for everything else. Add "
    "search_links' links so the Owner can check live prices, and say that prices from web pages "
    "are indicative. A basket is the items in the request, a List of the Owner's (read it with "
    "search_notes), or both. You never buy, book or pay: the Owner opens the links."
)
SERPAPI_ON = "search_flights, search_hotels and search_products search Google live."
SERPAPI_OFF = (
    "search_flights, search_hotels and search_products aren't set up (no SerpApi key): use web "
    "search and search_links instead."
)
GROCERIES_ON = "find_groceries and price_basket have the supermarket chains' own prices."
GROCERIES_OFF = (
    "Grocery prices are off (Settings → Shopping): for groceries, search the chains' websites."
)


def prompt_part(db: sqlite3.Connection, task_id: str) -> str | None:
    serpapi = db.execute("SELECT 1 FROM secrets WHERE name = ?", (KEY_SECRET,)).fetchone()
    return " ".join(
        [
            PROMPT,
            SERPAPI_ON if serpapi is not None else SERPAPI_OFF,
            GROCERIES_ON if groceries.is_on(db) else GROCERIES_OFF,
        ]
    )
