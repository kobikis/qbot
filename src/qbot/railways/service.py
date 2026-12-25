"""`Railways` (`app.state.railways`): what the railway's tools ask, on the app's side.

The station list changes a few times a year, so it is kept in memory for a day."""

import asyncio
from dataclasses import dataclass
from datetime import datetime, timedelta

import httpx

from qbot.deps import Clock
from qbot.railways.client import RailApi, RawTravel, TimeIs
from qbot.railways.stations import Station

STATIONS_KEPT = timedelta(days=1)
TRIPS_SHOWN = 5


@dataclass(frozen=True)
class _Kept:
    stations: list[Station]
    at: datetime


class Railways:
    def __init__(self, transport: httpx.AsyncBaseTransport | None, clock: Clock) -> None:
        self.api = RailApi(transport)
        self._clock = clock
        self._kept: _Kept | None = None

    async def stations(self) -> list[Station]:
        now = self._clock()
        if self._kept is not None and now - self._kept.at < STATIONS_KEPT:
            return self._kept.stations
        english, hebrew = await asyncio.gather(
            self.api.stations("English"), self.api.stations("Hebrew")
        )
        in_hebrew = {s.stationId: s for s in hebrew}
        stations: list[Station] = []
        for station in english:
            other = in_hebrew.get(station.stationId, station)
            stations.append(
                Station(
                    id=station.stationId,
                    english=station.stationName,
                    hebrew=other.stationName,
                    synonyms=(*station.synonyms, *other.synonyms),
                )
            )
        stations.sort(key=lambda s: s.english)
        self._kept = _Kept(stations, now)
        return stations

    async def trips(
        self, origin: Station, destination: Station, when: datetime, time_is: TimeIs
    ) -> list[RawTravel]:
        """The first trips leaving from `when`, or the last ones arriving by it, in order. `when`
        is Israel's local time, naive, as the railway's times are."""
        travels = await self.api.travels(
            origin.id, destination.id, when.date(), f"{when:%H:%M}", time_is
        )
        if time_is == "departure":
            travels = sorted(travels, key=lambda t: t.departureTime)
            return [t for t in travels if t.departureTime >= when][:TRIPS_SHOWN]
        travels = sorted(travels, key=lambda t: t.arrivalTime)
        return [t for t in travels if t.arrivalTime <= when][-TRIPS_SHOWN:]

    async def aclose(self) -> None:
        await self.api.aclose()
