"""The API behind rail.co.il as qbot reaches it: three fixed addresses on one host, never
following a redirect. The railway publishes no documentation for it that qbot knows of, so every
answer is parsed strictly, and one that doesn't fit is a `RailProblem`, never a guess. Tests hand
`RailApi` a fake railway's transport (`tests/support/fake_railway.py`).

Its times are Israel's local time with no offset, and stay so here (naive datetimes)."""

from datetime import date, datetime
from typing import Annotated, Any, Literal

import httpx
from pydantic import BaseModel, Field, NaiveDatetime, ValidationError

RAIL_API = "https://rail-api.rail.co.il"
TRAINS_PATH = "/rjpa/api/v1/timetable/searchTrain"
STATIONS_PATH = "/common/api/v1/stations"
UPDATES_PATH = "/common/api/v1/railupdates/"
# Not a secret: rail.co.il's own pages send this key to every visitor's browser.
WEBSITE_KEY = "5e64d66cf03f4547bcac5de2de06b566"
USER_AGENT = "qbot"
TIMEOUT_SECONDS = 15.0
# A day's trains on a busy line are about 150 KB.
MAX_ANSWER_BYTES = 3 * 1024 * 1024

UNREACHABLE = "Israel Railways didn't answer. Say so, and don't guess train times."
REFUSED = (
    "Israel Railways refused qbot's request (status {status}): its website's API may have "
    "changed. Say so, and don't guess train times."
)
UNREADABLE = (
    "Israel Railways answered in a way qbot can't read: its website's API may have changed. Say "
    "so, and don't guess train times."
)

type Language = Literal["English", "Hebrew"]
type TimeIs = Literal["departure", "arrival"]


class RailProblem(Exception):
    """The railway didn't answer with what was asked: in words for the model."""

    def __init__(self, words: str) -> None:
        super().__init__(words)
        self.words = words


# --- What the railway answers: only the fields qbot uses ---


class RawStation(BaseModel):
    stationId: Annotated[int, Field(ge=1)]
    stationName: Annotated[str, Field(min_length=1, max_length=200)]
    synonyms: list[Annotated[str, Field(max_length=200)]] = Field(default_factory=list[str])


class RawTrain(BaseModel):
    trainNumber: int
    orignStation: int  # The railway's own spelling.
    destinationStation: int
    originPlatform: int | None = None
    destPlatform: int | None = None
    departureTime: NaiveDatetime
    arrivalTime: NaiveDatetime
    predictedPctLoad: float | None = None


class RawMessage(BaseModel):
    message: str | None = None


class RawTravel(BaseModel):
    departureTime: NaiveDatetime
    arrivalTime: NaiveDatetime
    trains: Annotated[list[RawTrain], Field(min_length=1)]
    travelMessages: list[RawMessage] | None = None


class RawTravels(BaseModel):
    travels: list[RawTravel]


class RawUpdate(BaseModel):
    updateHeader: str | None = None
    updateContent: str | None = None
    updateLink: str | None = None
    stations: list[int] | None = None


class _Stations(BaseModel):
    result: Annotated[list[RawStation], Field(min_length=1)]


class _Travels(BaseModel):
    result: RawTravels


class _Updates(BaseModel):
    result: list[RawUpdate]


class RailApi:
    def __init__(self, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._client = httpx.AsyncClient(
            base_url=RAIL_API,
            transport=transport,
            follow_redirects=False,
            timeout=TIMEOUT_SECONDS,
            headers={"ocp-apim-subscription-key": WEBSITE_KEY, "user-agent": USER_AGENT},
        )

    async def stations(self, language: Language) -> list[RawStation]:
        query = {"LanguageId": language, "SystemType": "2"}
        return (await self._ask(_Stations, "GET", STATIONS_PATH, params=query)).result

    async def travels(
        self, origin: int, destination: int, day: date, time: str, time_is: TimeIs
    ) -> list[RawTravel]:
        """The day's trips (and, late in the day, the next one's), as the railway orders them."""
        body = {
            "fromStation": str(origin),
            "toStation": str(destination),
            "date": day.isoformat(),
            "hour": time,
            "scheduleType": "ByDeparture" if time_is == "departure" else "ByArrival",
            "systemType": "2",
            "languageId": "English",
        }
        return (await self._ask(_Travels, "POST", TRAINS_PATH, json=body)).result.travels

    async def updates(self, language: Language) -> list[RawUpdate]:
        query = {"LanguageId": language, "SystemType": "1"}
        return (await self._ask(_Updates, "GET", UPDATES_PATH, params=query)).result

    async def _ask[M: BaseModel](
        self, answer: type[M], method: str, path: str, **request: Any
    ) -> M:
        try:
            async with self._client.stream(method, path, **request) as response:
                if response.status_code != 200:
                    raise RailProblem(REFUSED.format(status=response.status_code))
                raw = bytearray()
                async for chunk in response.aiter_bytes():
                    raw += chunk
                    if len(raw) > MAX_ANSWER_BYTES:
                        raise RailProblem(UNREADABLE)
        except httpx.HTTPError as error:
            raise RailProblem(UNREACHABLE) from error
        try:
            return answer.model_validate_json(bytes(raw))
        except ValidationError as error:
            raise RailProblem(UNREADABLE) from error

    async def aclose(self) -> None:
        await self._client.aclose()


def minutes(start: datetime, end: datetime) -> int:
    return round((end - start).total_seconds() / 60)
