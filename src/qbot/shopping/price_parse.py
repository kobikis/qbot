"""A chain's price file read into products (qbot#49), pure. The files are gzipped XML published
by the chains, so they are read as data with caps: no DTD or entity is accepted, the unpacked
size and the number of items are capped, and each field is read by name and cut."""

import gzip
import re
import zlib
from collections.abc import Iterator
from dataclasses import dataclass
from typing import cast
from xml.etree.ElementTree import Element, ParseError, XMLPullParser

UNPACKED_MAX_BYTES = 400 * 1024 * 1024
ITEMS_MAX = 120_000
CHUNK = 256 * 1024
_REFUSED = re.compile(rb"<!(?:DOCTYPE|ENTITY)", re.IGNORECASE)
_CODE = re.compile(r"^\d{1,20}$")


class PriceFileUnreadable(Exception):
    """The file isn't a price file qbot reads: in words for Settings → Shopping."""


@dataclass(frozen=True)
class Product:
    code: str
    name: str
    maker: str
    size: str
    weighted: bool
    price: float


def _field(item: Element, name: str, limit: int = 200) -> str:
    for child in item:
        if child.tag.casefold() == name.casefold():
            return re.sub(r"\s+", " ", child.text or "").strip()[:limit]
    return ""


_UNKNOWN = frozenset({"לא ידוע", "unknown", "---"})


def _size(item: Element) -> str:
    quantity, unit = _field(item, "Quantity", 20), _field(item, "UnitQty", 30)
    if unit.casefold() in _UNKNOWN:
        unit = ""
    try:
        amount = float(quantity)
    except ValueError:
        return unit
    if amount <= 0 or not unit:
        return unit
    return f"{amount:g} {unit}"


def _product(item: Element) -> Product | None:
    code, name = _field(item, "ItemCode", 20), _field(item, "ItemName")
    try:
        price = float(_field(item, "ItemPrice", 20))
    except ValueError:
        return None
    if not _CODE.match(code) or not name or not 0 < price < 100_000:
        return None
    return Product(
        code=code,
        name=name,
        maker=_field(item, "ManufactureName", 80),
        size=_size(item),
        weighted=_field(item, "bIsWeighted", 5) == "1",
        price=round(price, 2),
    )


def _chunks(gzipped: bytes) -> Iterator[bytes]:
    unpacker = zlib.decompressobj(wbits=31)
    total = 0
    tail = b""
    data = memoryview(gzipped)
    for start in range(0, len(data), CHUNK):
        try:
            chunk = unpacker.decompress(data[start : start + CHUNK], UNPACKED_MAX_BYTES)
        except zlib.error:
            raise PriceFileUnreadable("The price file isn't a gzip file.") from None
        while chunk:
            total += len(chunk)
            if total > UNPACKED_MAX_BYTES:
                raise PriceFileUnreadable("The price file unpacks larger than qbot reads.")
            if _REFUSED.search(tail + chunk):
                raise PriceFileUnreadable("The price file declares a DTD, which qbot doesn't read.")
            tail = chunk[-16:]
            yield chunk
            chunk = unpacker.decompress(unpacker.unconsumed_tail, UNPACKED_MAX_BYTES)


def products(gzipped: bytes) -> list[Product]:
    """Every priced product in the file, a code once (the first price kept)."""
    parser: XMLPullParser[Element] = XMLPullParser(events=("end",))
    found: dict[str, Product] = {}
    items = 0
    try:
        for chunk in _chunks(gzipped):
            parser.feed(chunk)
            for _, element in cast(Iterator[tuple[str, Element]], parser.read_events()):
                if element.tag.casefold() not in ("item", "product"):
                    continue
                items += 1
                if items > ITEMS_MAX:
                    raise PriceFileUnreadable("The price file has more items than qbot reads.")
                product = _product(element)
                if product is not None:
                    found.setdefault(product.code, product)
                element.clear()
        parser.close()
    except ParseError:
        raise PriceFileUnreadable("The price file isn't well-formed XML.") from None
    except EOFError, gzip.BadGzipFile:
        raise PriceFileUnreadable("The price file is cut short.") from None
    if not found:
        raise PriceFileUnreadable("The price file lists no priced products.")
    return list(found.values())
