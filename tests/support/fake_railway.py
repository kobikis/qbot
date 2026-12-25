"""A fake Israel Railways: the three addresses of rail.co.il's API that `qbot.railways` asks, in
the shape the real one answered on 2026-12-25, so no test reaches it.

A trip is `trip(leaves, arrives, legs…)`; `FakeRailway.travels` is what every search answers.
`seen` keeps each request, `status` and `body` answer something else, and `down` nothing at all."""

import json
from typing import Any

import httpx

STATIONS: list[tuple[int, str, str, list[str], list[str]]] = [
    (3700, "Tel Aviv - Savidor Center", "תל אביב - סבידור מרכז", [], ["ארלוזורוב"]),
    (3600, "Tel Aviv - University - Expo", "תל אביב – האוניברסיטה - אקספו", [], []),
    (4600, "Tel Aviv - HaShalom", "תל אביב - השלום", [], ["עזריאלי"]),
    (4900, "Tel Aviv - HaHagana", "תל אביב - ההגנה", [], []),
    (2100, "Haifa - Merkaz HaShmona", "חיפה - מרכז השמונה", [], []),
    (2200, "Haifa - Bat Gallim", "חיפה - בת גלים", [], []),
    (1220, "HaMifrats Central Station", "מרכזית המפרץ", ["Haifa"], ["חיפה"]),
    (680, "Jerusalem - Yitzhak Navon", "ירושלים - יצחק נבון", [], []),
    (6700, "Jerusalem - Malha", "ירושלים - מלחה", ["Malha"], []),
    (7320, "Be'er Sheva - Center", "באר שבע - מרכז", [], []),
    (7300, "Be'er Sheva - North - University", "באר שבע - צפון - האוניברסיטה", [], []),
    (8600, "Ben Gurion Airport", 'נמל התעופה בן גוריון (נתב"ג)', [], ['נתב"ג']),
    (5000, "Lod", "לוד", [], ['נתב"ג']),
    (5150, "Lod - Ganne Aviv", "לוד - גני אביב", [], []),
]


def leg(
    number: int, origin: int, leaves: str, destination: int, arrives: str, load: float | None = None
) -> dict[str, Any]:
    return {
        "trainNumber": number,
        "orignStation": origin,
        "destinationStation": destination,
        "originPlatform": 1,
        "destPlatform": 2,
        "departureTime": leaves,
        "arrivalTime": arrives,
        "predictedPctLoad": load,
        "stopStations": [],
        "trainPosition": None,
    }


def trip(*legs: dict[str, Any], message: str | None = None) -> dict[str, Any]:
    return {
        "departureTime": legs[0]["departureTime"],
        "arrivalTime": legs[-1]["arrivalTime"],
        "freeSeats": 0,
        "trains": list(legs),
        "travelMessages": []
        if message is None
        else [{"sevirity": 1, "title": "Please note,", "message": message}],
    }


def direct(number: int, leaves: str, arrives: str, load: float | None = None) -> dict[str, Any]:
    """A direct trip from Tel Aviv - Savidor Center to Haifa - Merkaz HaShmona."""
    return trip(leg(number, 3700, leaves, 2100, arrives, load))


def update(
    header: str, content: str, stations: list[str], link: str | None = None
) -> dict[str, Any]:
    return {
        "updateId": "u",
        "date": "01.12.2023",
        "updateHeader": header,
        "updateContent": content,
        "updateLink": link,
        "stations": stations,
        "linkText": "For more details",
        "updateType": "Permanent",
    }


class FakeRailway:
    def __init__(self) -> None:
        self.travels: list[dict[str, Any]] = []
        self.updates: list[dict[str, Any]] = []
        self.seen: list[httpx.Request] = []
        self.down = False
        self.status = 200
        self.body: bytes | None = None

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handle)

    def paths(self) -> list[str]:
        return [request.url.path for request in self.seen]

    def searched(self) -> dict[str, Any]:
        """The body of the last search for trains."""
        found = [r for r in self.seen if r.url.path.endswith("/searchTrain")]
        return json.loads(found[-1].content)

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.seen.append(request)
        if self.down:
            raise httpx.ConnectError("The railway is down", request=request)
        if request.url.host != "rail-api.rail.co.il" or not request.headers.get(
            "ocp-apim-subscription-key"
        ):
            return httpx.Response(401)
        if self.status != 200:
            return httpx.Response(self.status, headers={"location": "https://elsewhere.example/"})
        if self.body is not None:
            return httpx.Response(200, content=self.body)
        hebrew = request.url.params.get("LanguageId") == "Hebrew"
        match request.method, request.url.path:
            case "GET", "/common/api/v1/stations":
                return _answer(
                    [
                        {
                            "stationId": number,
                            "stationName": he if hebrew else en,
                            "synonyms": also_he if hebrew else also_en,
                        }
                        for number, en, he, also_en, also_he in STATIONS
                    ]
                )
            case "GET", "/common/api/v1/railupdates/":
                return _answer(self.updates)
            case "POST", "/rjpa/api/v1/timetable/searchTrain":
                return _answer({"numOfResultsToShow": 5, "travels": self.travels})
            case _:
                return httpx.Response(404)


def _answer(result: Any) -> httpx.Response:
    return httpx.Response(200, json={"successStatus": 1, "statusCode": 200, "result": result})
