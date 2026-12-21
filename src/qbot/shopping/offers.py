"""Offers and how they rank (qbot#49), pure: the agent hands over the offers it found and the app
picks the cheapest of each part ("Flights", "Hotels", "Car hire", "Milk"…), so the order is
counted, not written by the model.

An offer's price is its total for what was asked (every traveller, every night), in one currency.
Offers in different currencies are never compared: each currency ranks apart. Every word is shown
as plain text in a Markdown table, its pipes and line breaks taken out, and a link is an https
address only.
"""

import re
from collections.abc import Sequence
from dataclasses import dataclass

TOP = 5
PARTS_MAX = 8
OFFERS_MAX = 80

# What a link may be: https, a host, and no character that could end a Markdown link or a cell.
LINK = re.compile(r"^https://[A-Za-z0-9.-]+(?::\d{1,5})?(?:[/?#][^\s<>()\[\]|`\"\\]*)?$")
CURRENCY = re.compile(r"^[A-Z]{3}$")

_SYMBOLS = {"ILS": "₪", "USD": "$", "EUR": "€", "GBP": "£"}


@dataclass(frozen=True)
class Offer:
    part: str
    what: str
    seller: str
    price: float
    currency: str
    details: str = ""
    link: str | None = None


def money(amount: float, currency: str) -> str:
    """₪1,234.50, €89, or 12.30 CHF: the currency's sign when it has a common one."""
    number = f"{amount:,.2f}".removesuffix(".00")
    symbol = _SYMBOLS.get(currency)
    return f"{symbol}{number}" if symbol else f"{number} {currency}"


def cell(text: str, limit: int = 200) -> str:
    """Words as one plain table cell: one line, no pipes, no Markdown marks, cut to `limit`."""
    one_line = re.sub(r"\s+", " ", text).strip()
    plain = re.sub(r"[|*_`~<>\[\]\\]", " ", one_line)
    plain = re.sub(r" {2,}", " ", plain).strip()
    return plain if len(plain) <= limit else plain[: limit - 1].rstrip() + "…"


def _key(offer: Offer) -> tuple[str, str, str, float, str]:
    return (
        offer.part.casefold(),
        offer.what.casefold(),
        offer.seller.casefold(),
        offer.price,
        offer.currency,
    )


def _unique(offers: Sequence[Offer]) -> list[Offer]:
    seen: set[tuple[str, str, str, float, str]] = set()
    kept: list[Offer] = []
    for offer in offers:
        if _key(offer) not in seen:
            seen.add(_key(offer))
            kept.append(offer)
    return kept


@dataclass(frozen=True)
class Ranked:
    """One part's cheapest offers in one currency, cheapest first, and how many more there were."""

    part: str
    currency: str
    top: tuple[Offer, ...]
    more: int


def rank(offers: Sequence[Offer], top: int = TOP) -> list[Ranked]:
    """Each part (in the order the parts first came) and currency, its `top` cheapest first. An
    offer sent twice counts once."""
    groups: dict[tuple[str, str], list[Offer]] = {}
    names: dict[str, str] = {}
    for offer in _unique(offers):
        part = names.setdefault(offer.part.casefold(), offer.part)
        groups.setdefault((part, offer.currency), []).append(offer)
    ranked: list[Ranked] = []
    for (part, currency), group in groups.items():
        cheapest = sorted(group, key=lambda o: o.price)
        ranked.append(Ranked(part, currency, tuple(cheapest[:top]), max(0, len(group) - top)))
    return ranked


def _table(group: Ranked) -> list[str]:
    lines = ["| # | Offer | Seller | Price | Details | Link |", "|---|---|---|---|---|---|"]
    for n, offer in enumerate(group.top, start=1):
        link = f"[open]({offer.link})" if offer.link else ""
        lines.append(
            f"| {n} | {cell(offer.what)} | {cell(offer.seller, 80)} | "
            f"{money(offer.price, offer.currency)} | {cell(offer.details)} | {link} |"
        )
    return lines


def comparison(title: str, offers: Sequence[Offer], top: int = TOP) -> str:
    """The comparison as Markdown: a heading per part and a table of its cheapest offers."""
    ranked = rank(offers, top)
    currencies: dict[str, set[str]] = {}
    for group in ranked:
        currencies.setdefault(group.part, set()).add(group.currency)
    lines = [f"## {cell(title, 120)}"]
    for group in ranked:
        apart = len(currencies[group.part]) > 1
        heading = f"### {cell(group.part, 40)}" + (f" (in {group.currency})" if apart else "")
        lines += ["", heading, "", *_table(group)]
        if group.more:
            lines.append(
                f"\n{group.more} more {'offer' if group.more == 1 else 'offers'} cost more."
            )
    if any(len(c) > 1 for c in currencies.values()):
        lines.append("\nOffers in different currencies are ranked apart: they aren't compared.")
    return "\n".join(lines)
