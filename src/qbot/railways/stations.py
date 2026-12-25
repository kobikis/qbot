"""Israel Railways' stations, and which one a name means (pure).

A name matches in English or Hebrew, whatever its case, quotes and hyphens. One that fits several
stations is never guessed: `find` gives them all, and the tool asks which. The exception is a bare
city with one main station (`_MAIN`), which people mean by the city's name alone."""

import re
from dataclasses import dataclass

_QUOTES = re.compile("['\"`\u2018\u2019\u201c\u201d\u05f3\u05f4]")
_BREAKS = re.compile(r"[^\w]+")

# What people call a main station, by its id.
_MAIN: dict[int, tuple[str, ...]] = {
    3700: ("tel aviv", "תל אביב", "תא"),
    680: ("jerusalem", "ירושלים"),
    2100: ("haifa", "חיפה"),
    7320: ("beer sheva", "beersheba", "beer sheba", "באר שבע"),
    400: ("modiin", "מודיעין"),
    8600: ("ben gurion", "airport", "tlv", "נתבג"),
}


@dataclass(frozen=True)
class Station:
    id: int
    english: str
    hebrew: str
    # Other names the railway knows it by.
    synonyms: tuple[str, ...] = ()

    @property
    def shown(self) -> str:
        return f"{self.english} ({self.hebrew}), id {self.id}"


def plain(name: str) -> str:
    """`name` as names are compared: lower case, no quotes, one space for anything else."""
    return _BREAKS.sub(" ", _QUOTES.sub("", name.casefold())).strip()


def matching(stations: list[Station], words: str) -> list[Station]:
    """Every station whose names, taken together, hold each of `words`."""
    wanted = plain(words).split()
    if not wanted:
        return []
    found: list[Station] = []
    for station in stations:
        names = " | ".join(plain(n) for n in (station.english, station.hebrew, *station.synonyms))
        if all(word in names for word in wanted):
            found.append(station)
    return found


def find(stations: list[Station], name: str) -> list[Station]:
    """The stations `name` may mean: one when it's clear, several to choose from, or none."""
    asked = plain(name)
    if asked.isdecimal():
        return [s for s in stations if str(s.id) == asked]
    exact = [s for s in stations if asked in (plain(s.english), plain(s.hebrew))]
    main = [s for s in stations if asked in _MAIN.get(s.id, ())]
    return exact or main or matching(stations, name)
