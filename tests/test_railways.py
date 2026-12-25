"""qbot's Israel Railways tools (qbot#110), through the gateway as the agent calls them, against a
fake railway: `find_trains`, `find_stations` and `rail_updates`."""

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient

import support.closing_area
from qbot.gateway import Gateway
from qbot.gateway.private_reads import closed_words
from qbot.gateway.tools import ToolRegistry, discover_tools
from qbot.railways.client import MAX_ANSWER_BYTES, UNREACHABLE, UNREADABLE
from qbot.railways.gateway_tools import tools as railway_tools
from qbot.railways.service import Railways
from qbot.settings import Settings
from qbot.tasks import external_reads
from support.clients import FakeClock
from support.closing_area.connections.gateway_tools import CALLS
from support.fake_railway import STATIONS, FakeRailway, direct, leg, trip, update
from support.fakes import MemorySecretStore
from support.gateway import agent_client, make_gateway, open_task


@pytest.fixture(autouse=True)
def _no_calls() -> Iterator[None]:
    CALLS.clear()
    yield
    CALLS.clear()


@pytest.fixture
def rail() -> FakeRailway:
    return FakeRailway()


@pytest.fixture
def clock() -> FakeClock:
    clock = FakeClock()
    clock.now = datetime(2026, 12, 27, 6, 0, 30, tzinfo=UTC)  # Sunday, 08:00 in Israel.
    return clock


@pytest.fixture
def gateway(
    settings: Settings, secret_store: MemorySecretStore, rail: FakeRailway, clock: FakeClock
) -> Gateway:
    gateway = make_gateway(
        settings,
        secret_store,
        tools=ToolRegistry([*railway_tools, *discover_tools(support.closing_area).all()]),
    )
    gateway.state.railways = Railways(rail.transport(), clock)
    gateway.clock = clock
    return gateway


@pytest.fixture
def agent(gateway: Gateway) -> Iterator[TestClient]:
    with agent_client(gateway, open_task(gateway)) as client:
        yield client


def _call(agent: TestClient, name: str, **arguments: Any) -> Any:
    return agent.post("/tools/call", json={"name": name, "arguments": arguments})


def _text(response: Any) -> str:
    assert response.status_code == 200, response.text
    return response.json()["content"][0]["text"]


def _refusal(response: Any) -> str:
    assert response.status_code == 502, response.text
    return response.json()["detail"]


def _to_haifa(agent: TestClient, **arguments: Any) -> Any:
    return _call(agent, "find_trains", origin="Tel Aviv", destination="Haifa", **arguments)


class TestFindTrains:
    def test_the_next_trains_from_now_in_israel_time(
        self, agent: TestClient, rail: FakeRailway
    ) -> None:
        rail.travels = [
            direct(114, "2026-12-27T07:59:00", "2026-12-27T09:00:00"),
            direct(24, "2026-12-27T08:00:00", "2026-12-27T09:07:00", 62.0),
            direct(118, "2026-12-27T23:41:00", "2026-12-28T00:48:00"),
        ]

        text = _text(_to_haifa(agent))

        assert rail.searched() == {
            "fromStation": "3700",
            "toStation": "2100",
            "date": "2026-12-27",
            "hour": "08:00",
            "scheduleType": "ByDeparture",
            "systemType": "2",
            "languageId": "English",
        }
        assert "Tel Aviv - Savidor Center" in text.splitlines()[0]
        assert "Sunday 27 December 2026, leaving from 08:00, Israel time" in text
        assert "train 114" not in text  # It has left.
        assert "- 08:00 → 09:07 (1h 07m, direct)" in text
        assert (
            "train 24: 08:00 Tel Aviv - Savidor Center platform 1 → "
            "09:07 Haifa - Merkaz HaShmona platform 2, expected 62% full"
        ) in text
        assert "- 23:41 → 00:48 on Mon 28 Dec" in text

    def test_a_change_and_the_railways_message(self, agent: TestClient, rail: FakeRailway) -> None:
        rail.travels = [
            trip(
                leg(756, 680, "2026-12-27T16:56:00", 4900, "2026-12-27T17:29:00"),
                leg(421, 4900, "2026-12-27T17:43:00", 7320, "2026-12-27T19:05:00"),
                message="The main\nentrance is\u202e closed.",
            )
        ]

        text = _text(
            _call(agent, "find_trains", origin="ירושלים", destination="Beer Sheva", time="16:30")
        )

        assert "- 16:56 → 19:05 (2h 09m, 1 change)" in text
        assert "train 421: 17:43 Tel Aviv - HaHagana platform 1" in text
        assert "The railway says: The main entrance is closed." in text

    def test_arriving_by_gives_the_last_ones_that_make_it(
        self, agent: TestClient, rail: FakeRailway
    ) -> None:
        rail.travels = [
            direct(n, f"2026-12-29T{n:02d}:00:00", f"2026-12-29T{n + 1:02d}:00:00")
            for n in range(5, 13)
        ]

        text = _text(_to_haifa(agent, day="2026-12-29", time="12:30", time_is="arrival"))

        assert rail.searched()["scheduleType"] == "ByArrival"
        assert [n for n in range(5, 13) if f"train {n}:" in text] == [7, 8, 9, 10, 11]

    def test_no_trains_is_said(self, agent: TestClient) -> None:
        assert "lists no trains" in _text(_to_haifa(agent, day="2026-12-26"))

    def test_another_day_starts_at_midnight(self, agent: TestClient, rail: FakeRailway) -> None:
        _text(_to_haifa(agent, day="2026-12-28"))
        assert rail.searched()["hour"] == "00:00"

    @pytest.mark.parametrize(
        "arguments",
        [{"time": "25:00"}, {"time": "8:00"}, {"day": "tomorrow"}, {"url": "https://x.example"}],
    )
    def test_arguments_are_strict(
        self, agent: TestClient, rail: FakeRailway, arguments: dict[str, str]
    ) -> None:
        assert _to_haifa(agent, **arguments).status_code == 422
        assert rail.seen == []


class TestStationNames:
    @pytest.mark.parametrize(
        ("name", "station"),
        [
            ("tel aviv", 3700),
            ("תל אביב", 3700),
            ('ת"א', 3700),
            ("Haifa", 2100),
            ("חיפה", 2100),
            ("Jerusalem", 680),
            ("Be'er Sheva", 7320),
            ("Beer Sheva North", 7300),
            ("hashalom", 4600),
            ("Lod", 5000),
            ("נתב״ג", 8600),
            ("6700", 6700),
        ],
    )
    def test_a_clear_name_is_one_station(
        self, agent: TestClient, rail: FakeRailway, name: str, station: int
    ) -> None:
        _text(_call(agent, "find_trains", origin=name, destination="2200"))
        assert rail.searched()["fromStation"] == str(station)

    def test_a_name_that_fits_several_is_never_guessed(
        self, agent: TestClient, rail: FakeRailway
    ) -> None:
        why = _refusal(_call(agent, "find_trains", origin="university", destination="Haifa"))

        assert "id 3600" in why
        assert "id 7300" in why
        assert not any("searchTrain" in path for path in rail.paths())

    @pytest.mark.parametrize("name", ["Atlantis", "9999", "---"])
    def test_an_unknown_name_says_what_to_do(self, agent: TestClient, name: str) -> None:
        why = _refusal(_call(agent, "find_trains", origin=name, destination="Haifa"))
        assert "find_stations" in why

    def test_a_trip_needs_two_stations(self, agent: TestClient) -> None:
        response = _call(agent, "find_trains", origin="Tel Aviv", destination="3700")
        assert "same station" in _refusal(response)

    def test_the_list_whole_or_filtered_is_kept_for_a_day(
        self, agent: TestClient, rail: FakeRailway, clock: FakeClock
    ) -> None:
        assert _text(_call(agent, "find_stations")).startswith(f"{len(STATIONS)} stations")
        found = _text(_call(agent, "find_stations", filter="באר שבע"))
        assert found.startswith("2 stations")
        assert "Be'er Sheva - Center (באר שבע - מרכז), id 7320" in found
        assert "No Israel Railways station" in _text(_call(agent, "find_stations", filter="Paris"))
        assert len(rail.seen) == 2  # English and Hebrew, once.

        clock.advance(timedelta(days=1))
        _text(_call(agent, "find_stations"))
        assert len(rail.seen) == 4


class TestUpdates:
    def test_all_of_them_or_one_stations(self, agent: TestClient, rail: FakeRailway) -> None:
        rail.updates = [
            update("Line closed", "No trains\nto Navon.", ["680"], "https://www.rail.co.il?page=a"),
            update("Show at the Expo", "Extra trains.", ["3600"], "https://evil.example/?x"),
            update("Refunds", "", []),
        ]

        every = _text(_call(agent, "rail_updates"))
        assert (
            "- Line closed [Jerusalem - Yitzhak Navon]: No trains to Navon. "
            "(https://www.rail.co.il?page=a)"
        ) in every
        assert "evil.example" not in every

        one = _text(_call(agent, "rail_updates", station="Jerusalem", language="Hebrew"))
        assert "Line closed" in one
        assert "Refunds" in one
        assert "Expo" not in one
        assert rail.seen[-1].url.params["LanguageId"] == "Hebrew"

    def test_none_is_said_and_long_ones_are_cut(self, agent: TestClient, rail: FakeRailway) -> None:
        assert "has no announcements" in _text(_call(agent, "rail_updates"))

        rail.updates = [update(f"Update {n}", "word " * 1000, []) for n in range(30)]
        text = _text(_call(agent, "rail_updates"))
        assert "10 more aren't shown." in text
        assert len(text) < 20_000


class TestWhenTheRailwayFails:
    def test_it_doesnt_answer(self, agent: TestClient, rail: FakeRailway) -> None:
        rail.down = True
        assert _refusal(_to_haifa(agent)) == UNREACHABLE

    @pytest.mark.parametrize("status", [302, 401, 404, 500])
    def test_it_refuses_and_a_redirect_isnt_followed(
        self, agent: TestClient, rail: FakeRailway, status: int
    ) -> None:
        rail.status = status
        assert f"(status {status})" in _refusal(_call(agent, "rail_updates"))
        assert {r.url.host for r in rail.seen} == {"rail-api.rail.co.il"}

    @pytest.mark.parametrize(
        "body",
        [b"<html>", b"{}", b'{"result": null}', b'{"result": []}', b" " * (MAX_ANSWER_BYTES + 1)],
    )
    def test_an_answer_it_cant_read_is_never_guessed_at(
        self, agent: TestClient, rail: FakeRailway, body: bytes
    ) -> None:
        rail.body = body
        assert _refusal(_call(agent, "find_stations")) == UNREADABLE

    def test_a_failed_list_isnt_kept(self, agent: TestClient, rail: FakeRailway) -> None:
        rail.down = True
        _refusal(_call(agent, "find_stations"))
        rail.down = False
        _text(_call(agent, "find_stations"))


class TestTheTrustModel:
    def test_the_task_is_marked_external_and_nothing_closes(
        self, gateway: Gateway, agent: TestClient
    ) -> None:
        _text(_call(agent, "find_stations"))

        with gateway.database.connect() as db:
            assert external_reads.has_read(db, "task-1")
        assert agent.post("/tools/list", json={}).json()["closed"] == []

    def test_they_close_after_a_private_read(self, agent: TestClient, rail: FakeRailway) -> None:
        _text(_call(agent, "read_notes", text="dentist"))

        response = _to_haifa(agent)

        assert response.status_code == 403
        assert response.json()["detail"] == closed_words("find_trains", "Israel Railways")
        assert rail.seen == []

    def test_the_model_finds_them_by_searching(self, agent: TestClient) -> None:
        listed = agent.post("/tools/list", json={}).json()["tools"]
        ours = {
            t["name"]: t["searchable"]
            for t in listed
            if t["name"] in {"find_trains", "find_stations", "rail_updates"}
        }
        assert ours == {"find_trains": True, "find_stations": True, "rail_updates": True}
