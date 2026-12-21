"""The supermarket chains' prices in qbot's database (qbot#49): turning them on and off, keeping
each chain's newest file, finding products, and pricing a basket at every chain.

A basket item is a barcode (the same at every chain for a packaged product) or words. Words are
matched against the chains' own product names, in Hebrew: every word of the item must be a word
of the name, allowing for plurals and final letters ("מלפפונים" finds "מלפפון"). Among the
matches, qbot prefers one sold by weight when the item is by the kilo, then a name that starts
with the item's first word, then the shortest name, then the cheapest.

A chain is ranked by how many of the basket's items it has, then by its total, so a chain missing
items never looks cheapest.
"""

import re
import sqlite3
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta

from qbot.deps import timestamp
from qbot.shopping.chains import BY_ID, CHAINS
from qbot.shopping.offers import cell, money
from qbot.shopping.price_parse import Product

TOP = 5
FOUND_MAX = 20
CANDIDATES_MAX = 400
STALE_HOURS = 20
RETRY_HOURS = 3

_FINALS = str.maketrans("ךםןףץ", "כמנפצ")
_SUFFIXES = ("יות", "ים", "ות", "יה", "ה")
_WORD = re.compile(r"[^\s,;:()\"'/\\]+")
_KILO = re.compile(r"(?:(\d+(?:\.\d+)?)\s*)?(?:ק\"ג|קג|קילו|קילוגרם|kg|kilo)\b", re.IGNORECASE)


@dataclass(frozen=True)
class ChainState:
    id: str
    name: str
    store: str | None
    store_name: str | None
    items: int
    updated_at: str | None
    tried_at: str | None
    problem: str | None


@dataclass(frozen=True)
class Item:
    """What to buy: a barcode or words, how many (kilos when `by_weight`)."""

    words: str | None = None
    barcode: str | None = None
    quantity: float = 1
    by_weight: bool = False

    @property
    def label(self) -> str:
        return self.words or f"barcode {self.barcode}"


@dataclass(frozen=True)
class Found:
    chain: str
    code: str
    name: str
    maker: str
    size: str
    weighted: bool
    price: float


def is_on(db: sqlite3.Connection) -> bool:
    return db.execute("SELECT 1 FROM grocery_chains LIMIT 1").fetchone() is not None


def turn_on(db: sqlite3.Connection) -> None:
    db.executemany(
        "INSERT OR IGNORE INTO grocery_chains (chain) VALUES (?)", [(c.id,) for c in CHAINS]
    )


def turn_off(db: sqlite3.Connection) -> None:
    db.execute("DELETE FROM grocery_chains")


def states(db: sqlite3.Connection) -> list[ChainState]:
    rows = {row["chain"]: row for row in db.execute("SELECT * FROM grocery_chains")}
    return [
        ChainState(
            id=chain.id,
            name=chain.name,
            store=row["store"],
            store_name=row["store_name"],
            items=row["items"],
            updated_at=row["updated_at"],
            tried_at=row["tried_at"],
            problem=row["problem"],
        )
        for chain in CHAINS
        if (row := rows.get(chain.id)) is not None
    ]


def due(db: sqlite3.Connection, now: datetime, force: bool = False) -> list[str]:
    """The chains to fetch now: never fetched, older than a day's file, or failed a while ago."""
    stale = timestamp(now.replace(microsecond=0) - timedelta(hours=STALE_HOURS))
    retry = timestamp(now.replace(microsecond=0) - timedelta(hours=RETRY_HOURS))
    rows = db.execute(
        "SELECT chain FROM grocery_chains WHERE ? OR ((updated_at IS NULL OR updated_at < ?) "
        "AND (tried_at IS NULL OR tried_at < ? OR problem IS NULL))",
        (force, stale, retry),
    ).fetchall()
    return [row["chain"] for row in rows if row["chain"] in BY_ID]


def tried(db: sqlite3.Connection, chain: str, now: datetime, problem: str) -> None:
    db.execute(
        "UPDATE grocery_chains SET tried_at = ?, problem = ? WHERE chain = ?",
        (timestamp(now), problem, chain),
    )


def replace(
    db: sqlite3.Connection,
    chain: str,
    now: datetime,
    store: str,
    store_name: str,
    products: Sequence[Product],
) -> bool:
    """The chain's products, all at once. False when the chain was turned off meanwhile."""
    if db.execute("SELECT 1 FROM grocery_chains WHERE chain = ?", (chain,)).fetchone() is None:
        return False
    db.execute("DELETE FROM grocery_products WHERE chain = ?", (chain,))
    db.executemany(
        "INSERT INTO grocery_products (chain, code, name, maker, size, weighted, price) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        [(chain, p.code, p.name, p.maker, p.size, int(p.weighted), p.price) for p in products],
    )
    db.execute(
        "UPDATE grocery_chains SET store = ?, store_name = ?, items = ?, updated_at = ?, "
        "tried_at = ?, problem = NULL WHERE chain = ?",
        (store, store_name, len(products), timestamp(now), timestamp(now), chain),
    )
    return True


def _stem(word: str) -> str:
    word = word.casefold().translate(_FINALS)
    for suffix in _SUFFIXES:
        if word.endswith(suffix.translate(_FINALS)) and len(word) - len(suffix) >= 3:
            return word[: -len(suffix)]
    return word


def words_of(text: str) -> list[str]:
    return _WORD.findall(text)


def _matches(query: list[str], name: str) -> bool:
    stems = {_stem(w) for w in words_of(name)}
    lowered = name.casefold()
    for word in query:
        if any(ch.isdigit() for ch in word):
            if word.casefold() not in lowered:
                return False
        elif _stem(word) not in stems:
            return False
    return True


def _found(row: sqlite3.Row) -> Found:
    return Found(
        chain=row["chain"],
        code=row["code"],
        name=row["name"],
        maker=row["maker"],
        size=row["size"],
        weighted=bool(row["weighted"]),
        price=row["price"],
    )


def _candidates(db: sqlite3.Connection, query: list[str], chain: str | None) -> list[Found]:
    longest = max((w for w in query if not any(c.isdigit() for c in w)), key=len, default=None)
    if longest is None:
        return []
    stem = _stem(longest)
    probe = stem[:-1] if len(stem) > 3 else stem
    sql = "SELECT * FROM grocery_products WHERE name LIKE ?"
    params: list[object] = [f"%{probe}%"]
    if chain is not None:
        sql += " AND chain = ?"
        params.append(chain)
    rows = db.execute(sql + " LIMIT ?", [*params, CANDIDATES_MAX * 10]).fetchall()
    return [f for f in map(_found, rows) if _matches(query, f.name)]


type Order = tuple[bool, bool, int, float]


def _order(item: Item, query: list[str]) -> Callable[[Found], Order]:
    first = _stem(query[0]) if query else ""

    def key(found: Found) -> Order:
        starts = bool(words_of(found.name)) and _stem(words_of(found.name)[0]) == first
        return (
            item.by_weight and not found.weighted,
            not starts,
            len(words_of(found.name)),
            found.price,
        )

    return key


def parsed(words: str, quantity: float = 1, by_weight: bool = False) -> Item:
    """An item from words, reading "a kilo of"/"2 ק"ג" as by weight."""
    kilo = _KILO.search(words)
    if kilo is None:
        return Item(words=words.strip(), quantity=quantity, by_weight=by_weight)
    rest = (words[: kilo.start()] + words[kilo.end() :]).strip()
    amount = float(kilo.group(1)) if kilo.group(1) else quantity
    return Item(words=rest or words.strip(), quantity=amount, by_weight=True)


def find(db: sqlite3.Connection, words: str, limit: int = FOUND_MAX) -> list[list[Found]]:
    """Products named by `words`, best match first: each barcode once, with its price at every
    chain that sells it, cheapest first."""
    item = parsed(words)
    query = words_of(item.words or "")
    by_code: dict[str, list[Found]] = {}
    for found in sorted(_candidates(db, query, None), key=_order(item, query)):
        if found.code in by_code or len(by_code) < limit:
            by_code.setdefault(found.code, []).append(found)
    return [sorted(sold, key=lambda f: f.price) for sold in by_code.values()]


def _pick(db: sqlite3.Connection, chain: str, item: Item) -> Found | None:
    if item.barcode is not None:
        row = db.execute(
            "SELECT * FROM grocery_products WHERE chain = ? AND code = ?", (chain, item.barcode)
        ).fetchone()
        if row is not None:
            return _found(row)
        if item.words is None:
            return None
    query = words_of(item.words or "")
    found = sorted(_candidates(db, query, chain), key=_order(item, query))
    return found[0] if found else None


@dataclass(frozen=True)
class Line:
    item: Item
    found: Found

    @property
    def cost(self) -> float:
        return round(self.found.price * self.item.quantity, 2)


@dataclass(frozen=True)
class ChainBasket:
    chain: ChainState
    lines: tuple[Line, ...]
    missing: tuple[Item, ...]

    @property
    def total(self) -> float:
        return round(sum(line.cost for line in self.lines), 2)


def price(db: sqlite3.Connection, items: Sequence[Item], top: int = TOP) -> list[ChainBasket]:
    """The `top` cheapest chains for the basket: most items found, then the lowest total."""
    baskets: list[ChainBasket] = []
    for chain in states(db):
        if chain.items == 0:
            continue
        lines: list[Line] = []
        missing: list[Item] = []
        for item in items:
            found = _pick(db, chain.id, item)
            if found is None:
                missing.append(item)
            else:
                lines.append(Line(item, found))
        baskets.append(ChainBasket(chain, tuple(lines), tuple(missing)))
    baskets.sort(key=lambda b: (len(b.missing), b.total))
    return baskets[:top]


def _amount(line: Line) -> str:
    if line.found.weighted or line.item.by_weight:
        return f"{line.item.quantity:g} kg"
    return f"x {line.item.quantity:g}" if line.item.quantity != 1 else ""


def basket_words(baskets: Sequence[ChainBasket], count: int) -> str:
    if not baskets:
        return "No chain's prices are loaded yet."
    lines = [
        f"The {len(baskets)} cheapest chains for {count} item{'s' if count != 1 else ''}, from "
        "the chains' own price files (shelf prices, before promotions):",
        "",
        "| # | Chain | Total | Has | Missing |",
        "|---|---|---|---|---|",
    ]
    for n, basket in enumerate(baskets, start=1):
        missing = ", ".join(cell(item.label, 40) for item in basket.missing) or "—"
        lines.append(
            f"| {n} | {basket.chain.name} | {money(basket.total, 'ILS')} | "
            f"{len(basket.lines)}/{count} | {missing} |"
        )
    for basket in baskets:
        lines += ["", f"{basket.chain.name} ({cell(basket.chain.store_name or '', 60)}):"]
        for line in basket.lines:
            amount = _amount(line)
            lines.append(
                f"- {cell(line.item.label, 60)}: {cell(line.found.name, 80)}"
                f"{f' ({cell(line.found.size, 30)})' if line.found.size else ''}, "
                f"{money(line.found.price, 'ILS')}{' /kg' if line.found.weighted else ''}"
                f"{f' {amount}' if amount else ''} = {money(line.cost, 'ILS')} "
                f"[barcode {line.found.code}]"
            )
    return "\n".join(lines)


def _chain_name(chain: str) -> str:
    return BY_ID[chain].name if chain in BY_ID else chain


def found_words(words: str, found: Sequence[Sequence[Found]]) -> str:
    if not found:
        return (
            f"No chain's product matches “{cell(words, 100)}”. The chains name products in "
            "Hebrew: try the Hebrew word, singular (מלפפון, ביצים, חלב 3%)."
        )
    lines = [f"Products matching “{cell(words, 100)}”, best match first:"]
    for sold in found:
        f = sold[0]
        maker = f", {cell(f.maker, 40)}" if f.maker and f.maker not in ("---", "לא ידוע") else ""
        per = " /kg" if f.weighted else ""
        prices = ", ".join(f"{_chain_name(s.chain)} {money(s.price, 'ILS')}{per}" for s in sold)
        size = f" ({cell(f.size, 30)})" if f.size else ""
        lines.append(f"- barcode {f.code}: {cell(f.name, 80)}{size}{maker} · {prices}")
    return "\n".join(lines)
