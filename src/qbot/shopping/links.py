"""Pre-filled search links (qbot#49), pure: where the Owner sees live prices for themselves, with
what they asked already filled in. Making a link sends nothing anywhere; the Owner opens it.

Each site's address is built here from checked parts (airport codes, dates, counts, words that
are URL-encoded), so the model never writes an address itself.
"""

import re
from dataclasses import dataclass
from datetime import date
from typing import Literal
from urllib.parse import quote, quote_plus, urlencode

type Kind = Literal["flights", "hotels", "cars", "products"]

IATA = re.compile(r"^[A-Z]{3}$")


@dataclass(frozen=True)
class Trip:
    """Who travels and when. A child is under 18; `children_ages` has one age per child."""

    start: date
    end: date | None = None
    adults: int = 1
    children_ages: tuple[int, ...] = ()
    rooms: int = 1


@dataclass(frozen=True)
class Link:
    site: str
    url: str


def _people(trip: Trip) -> str:
    adults = f"{trip.adults} adult{'s' if trip.adults != 1 else ''}"
    if not trip.children_ages:
        return adults
    ages = ", ".join(str(a) for a in trip.children_ages)
    n = len(trip.children_ages)
    return f"{adults} and {n} child{'ren' if n != 1 else ''} (aged {ages})"


def _code(place: str) -> str:
    """An airport code as Skyscanner wants it (FLR), whatever its case; other words as typed."""
    return place.upper() if re.fullmatch(r"[A-Za-z]{3}", place) else place


def flights(origin: str, destination: str, trip: Trip) -> list[Link]:
    origin, destination = _code(origin), _code(destination)
    words = f"Flights from {origin} to {destination} on {trip.start.isoformat()}"
    if trip.end is not None:
        words += f" returning {trip.end.isoformat()}"
    words += f" for {_people(trip)}"
    links = [
        Link("Google Flights", "https://www.google.com/travel/flights?" + urlencode({"q": words}))
    ]
    if IATA.match(origin) and IATA.match(destination):
        path = f"{origin.lower()}/{destination.lower()}/{trip.start:%y%m%d}/"
        if trip.end is not None:
            path += f"{trip.end:%y%m%d}/"
        query = {"adultsv2": str(trip.adults)}
        if trip.children_ages:
            query["childrenv2"] = "|".join(str(a) for a in trip.children_ages)
        links.append(
            Link(
                "Skyscanner",
                f"https://www.skyscanner.net/transport/flights/{path}?{urlencode(query)}",
            )
        )
    return links


def hotels(place: str, trip: Trip) -> list[Link]:
    end = trip.end if trip.end is not None else trip.start
    booking: list[tuple[str, str]] = [
        ("ss", place),
        ("checkin", trip.start.isoformat()),
        ("checkout", end.isoformat()),
        ("group_adults", str(trip.adults)),
        ("group_children", str(len(trip.children_ages))),
        ("no_rooms", str(trip.rooms)),
        *(("age", str(age)) for age in trip.children_ages),
    ]
    words = (
        f"Hotels in {place} from {trip.start.isoformat()} to {end.isoformat()} for {_people(trip)}"
    )
    return [
        Link("Google Hotels", "https://www.google.com/travel/hotels?" + urlencode({"q": words})),
        Link("Booking.com", "https://www.booking.com/searchresults.html?" + urlencode(booking)),
    ]


def cars(place: str, trip: Trip) -> list[Link]:
    end = trip.end if trip.end is not None else trip.start
    days = f"{trip.start.isoformat()}/{end.isoformat()}"
    kayak = f"https://www.kayak.com/cars/{quote(place, safe='')}/{days}"
    words = f"car hire {place} {trip.start.isoformat()} to {end.isoformat()}"
    return [
        Link("Kayak", kayak),
        Link("Google", "https://www.google.com/search?" + urlencode({"q": words})),
    ]


def products(query: str) -> list[Link]:
    q = quote_plus(query)
    return [
        Link("Google Shopping", f"https://www.google.com/search?tbm=shop&q={q}"),
        Link("Zap", f"https://www.zap.co.il/search.aspx?keyword={q}"),
        Link("Amazon", f"https://www.amazon.com/s?k={q}"),
        Link("eBay", f"https://www.ebay.com/sch/i.html?_nkw={q}"),
        Link("AliExpress", f"https://www.aliexpress.com/wholesale?SearchText={q}"),
    ]


def words(title: str, links: list[Link]) -> str:
    lines = [title, *(f"- [{link.site}]({link.url})" for link in links)]
    return "\n".join(lines)
