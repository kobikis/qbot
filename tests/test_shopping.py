"""Shopping (qbot#49), through the gateway as the agent calls it and Settings → Shopping as the
Owner does, against a fake SerpApi and fake chains' price sites:

- `compare_offers` ranks what the agent found: the 5 cheapest of each part, counted by the app;
- `search_links` makes pre-filled search links;
- `search_flights`, `search_hotels`, `search_products` search Google through SerpApi with the
  Owner's key, outbound to serpapi.com and external content;
- `find_groceries` and `price_basket` price a basket at every chain from the chains' own files,
  which the app fetches only once the Owner turns them on.
"""

import gzip
from collections.abc import Iterator
from datetime import timedelta
from typing import Any, cast

import pytest
from fastapi.testclient import TestClient

import support.closing_area
from qbot.db import Database
from qbot.gateway import Gateway
from qbot.gateway.private_reads import closed_words
from qbot.gateway.tools import ToolRegistry, discover_tools
from qbot.settings import Settings
from qbot.shopping import groceries, links, offers, price_parse
from qbot.shopping.gateway_tools import tools as shopping_tools
from qbot.shopping.offers import Offer
from qbot.shopping.serpapi import KEY_SECRET
from qbot.shopping.service import Shopping
from qbot.shopping.task_prompt import prompt_part
from qbot.tasks import external_reads
from support.authenticator import SoftAuthenticator
from support.clients import FakeClock, local_client, register_owner
from support.closing_area.connections.gateway_tools import CALLS
from support.fake_price_files import FakePriceSites, Row, price_file
from support.fake_serpapi import KEY, FakeSerpApi
from support.fakes import MemorySecretStore
from support.gateway import agent_client, make_gateway, open_task

MILK = "7290004131074"
EGGS = "7290001201572"


@pytest.fixture(autouse=True)
def _no_calls() -> Iterator[None]:
    CALLS.clear()
    yield
    CALLS.clear()


@pytest.fixture
def serpapi() -> FakeSerpApi:
    return FakeSerpApi()


@pytest.fixture
def sites() -> FakePriceSites:
    return FakePriceSites(
        shufersal=price_file(
            [
                (MILK, "חלב בקרטון 3% שומן 1 ל", 7.35, False),
                (EGGS, "ביצים ארוזות XL 12 יחידות", 15.81, False),
                ("7290000000046", "מלפפון", 9.90, True),
                ("4800888219510", "דאו סטיק מלפפון 50", 17.90, False),
            ]
        ),
        portal={
            "RamiLevi": (
                "036",
                price_file(
                    [
                        (MILK, "חלב תנובה 3% שומן 1", 7.20, False),
                        (EGGS, "ביצים XL 12", 16.50, False),
                        ("7290000000099", "מלפפונים", 4.90, True),
                        ("7290020498342", "מלפפון במלח בינוני", 6.90, False),
                    ],
                    "036",
                ),
            ),
            "osherad": ("002", price_file([(MILK, "חלב 3% 1 ליטר", 6.90, False)], "002")),
        },
    )


@pytest.fixture
def gateway(
    settings: Settings,
    secret_store: MemorySecretStore,
    serpapi: FakeSerpApi,
    sites: FakePriceSites,
) -> Gateway:
    gateway = make_gateway(
        settings,
        secret_store,
        tools=ToolRegistry([*shopping_tools, *discover_tools(support.closing_area).all()]),
    )
    gateway.state.shopping = Shopping(
        gateway.database,
        secret_store,
        FakeClock(),
        serpapi_transport=serpapi.transport(),
        price_files_transport=sites.transport(),
    )
    return gateway


def _call(client: TestClient, name: str, **arguments: Any) -> Any:
    return client.post("/tools/call", json={"name": name, "arguments": arguments})


def _text(response: Any) -> str:
    assert response.status_code == 200, response.text
    return response.json()["content"][0]["text"]


def _offer(part: str, seller: str, price: float, currency: str = "EUR", **more: Any) -> Any:
    return {
        "part": part,
        "what": f"{part} at {seller}",
        "seller": seller,
        "price": price,
        "currency": currency,
        **more,
    }


class TestCompareOffers:
    def test_the_five_cheapest_of_each_part_come_first_counted_by_the_app(
        self, gateway: Gateway
    ) -> None:
        flights = [
            _offer("Flights", f"Airline {n}", price)
            for n, price in enumerate([900, 450, 700, 1200, 300, 650, 800])
        ]
        hotels = [_offer("Hotels", "Siena B&B", 1400, link="https://bnb.example/siena?n=7")]

        with agent_client(gateway, open_task(gateway)) as client:
            text = _text(
                _call(client, "compare_offers", title="Tuscany, July", offers=[*flights, *hotels])
            )

        assert text.splitlines()[:6] == [
            "## Tuscany, July",
            "",
            "### Flights",
            "",
            "| # | Offer | Seller | Price | Details | Link |",
            "|---|---|---|---|---|---|",
        ]
        prices = [
            line.split(" | ")[3]
            for line in text.splitlines()
            if line.startswith("| ") and "Flights at" in line
        ]
        assert prices == ["€300", "€450", "€650", "€700", "€800"]
        assert "2 more offers cost more." in text
        assert (
            "| 1 | Hotels at Siena B&B | Siena B&B | €1,400 |  | "
            "[open](https://bnb.example/siena?n=7) |" in text
        )

    def test_currencies_rank_apart_and_an_offer_sent_twice_counts_once(
        self, gateway: Gateway
    ) -> None:
        sent = [
            _offer("Car hire", "Hertz", 400),
            _offer("Car hire", "Hertz", 400),
            _offer("Car hire", "Shlomo Sixt", 1500, "ILS"),
        ]

        with agent_client(gateway, open_task(gateway)) as client:
            text = _text(_call(client, "compare_offers", title="Cars", offers=sent))

        assert "### Car hire (in EUR)" in text
        assert "### Car hire (in ILS)" in text
        assert text.count("Hertz | €400") == 1
        assert "ranked apart" in text

    def test_words_are_plain_cells_and_a_link_is_https_only(self, gateway: Gateway) -> None:
        sneaky = _offer("Hotels", "A | B\n**bold** [x](javascript:1)", 99)

        with agent_client(gateway, open_task(gateway)) as client:
            text = _text(_call(client, "compare_offers", title="Stay", offers=[sneaky]))
            for link in [
                "http://plain.example",
                "javascript:alert(1)",
                "https://x.example/a)(b",
                "https://x.example/ space",
            ]:
                refused = _call(
                    client,
                    "compare_offers",
                    title="Stay",
                    offers=[_offer("Hotels", "X", 1, link=link)],
                )
                assert refused.status_code == 422, link

        row = next(line for line in text.splitlines() if line.startswith("| 1 |"))
        assert row.count("|") == 7
        assert "**" not in row
        assert "[x]" not in row

    def test_its_caps(self, gateway: Gateway) -> None:
        with agent_client(gateway, open_task(gateway)) as client:
            many = [_offer("Flights", "A", 1)] * (offers.OFFERS_MAX + 1)
            assert _call(client, "compare_offers", title="T", offers=many).status_code == 422
            parts = [_offer(f"Part {n}", "A", 1) for n in range(offers.PARTS_MAX + 1)]
            refused = _call(client, "compare_offers", title="T", offers=parts)
            assert refused.status_code == 502
            assert (
                _call(
                    client, "compare_offers", title="T", offers=[_offer("F", "A", -1)]
                ).status_code
                == 422
            )
            assert (
                _call(
                    client, "compare_offers", title="T", offers=[_offer("F", "A", 1, "euro")]
                ).status_code
                == 422
            )

    def test_money(self) -> None:
        assert offers.money(1234.5, "ILS") == "₪1,234.50"
        assert offers.money(89, "EUR") == "€89"
        assert offers.money(12.3, "CHF") == "12.30 CHF"
        assert (
            offers.rank([Offer("A", "x", "s", 2, "EUR"), Offer("a", "y", "s", 1, "EUR")])[0]
            .top[0]
            .what
            == "y"
        )


class TestSearchLinks:
    def test_flights_hotels_and_cars_for_a_family(self, gateway: Gateway) -> None:
        trip = {"start": "2027-07-10", "end": "2027-07-20", "adults": 3, "children_ages": [15]}
        with agent_client(gateway, open_task(gateway)) as client:
            flights = _text(
                _call(client, "search_links", kind="flights", where="flr", origin="TLV", **trip)
            )
            hotels = _text(
                _call(client, "search_links", kind="hotels", where="Tuscany", rooms=2, **trip)
            )
            cars = _text(
                _call(client, "search_links", kind="cars", where="Florence Airport", **trip)
            )

        assert (
            "https://www.skyscanner.net/transport/flights/tlv/flr/270710/270720/"
            "?adultsv2=3&childrenv2=15" in flights
        )
        assert "Flights+from+TLV+to+FLR+on+2027-07-10+returning+2027-07-20" in flights
        assert (
            "https://www.booking.com/searchresults.html?ss=Tuscany&checkin=2027-07-10"
            "&checkout=2027-07-20&group_adults=3&group_children=1&no_rooms=2&age=15" in hotels
        )
        assert "https://www.kayak.com/cars/Florence%20Airport/2027-07-10/2027-07-20" in cars

    def test_products_and_what_is_needed(self, gateway: Gateway) -> None:
        with agent_client(gateway, open_task(gateway)) as client:
            products = _text(_call(client, "search_links", kind="products", where="espresso (x1)"))
            no_day = _call(client, "search_links", kind="hotels", where="Siena")
            no_origin = _call(
                client, "search_links", kind="flights", where="FLR", start="2027-07-10"
            )
            backwards = _call(
                client,
                "search_links",
                kind="cars",
                where="Siena",
                start="2027-07-10",
                end="2027-07-01",
            )

        assert "https://www.zap.co.il/search.aspx?keyword=espresso+%28x1%29" in products
        assert no_day.status_code == 502
        assert "`start`" in no_day.json()["detail"]
        assert no_origin.status_code == 502
        assert backwards.status_code == 502

    def test_a_city_name_gets_google_only(self) -> None:
        found = links.flights("Tel Aviv", "Florence", links.Trip(start=FakeClock()().date()))
        assert [link.site for link in found] == ["Google Flights"]


class TestSerpApi:
    def test_with_no_key_it_says_where_to_save_one(
        self, gateway: Gateway, serpapi: FakeSerpApi
    ) -> None:
        with agent_client(gateway, open_task(gateway)) as client:
            refused = _call(client, "search_products", query="espresso machine")

        assert refused.status_code == 502
        assert "serpapi-api-key in Settings → Secrets" in refused.json()["detail"]
        assert serpapi.searches == []

    def test_flights_cheapest_first_and_the_task_read_external_content(
        self, gateway: Gateway, secret_store: MemorySecretStore, serpapi: FakeSerpApi
    ) -> None:
        secret_store.write(KEY_SECRET, KEY)
        with agent_client(gateway, open_task(gateway)) as client:
            text = _text(
                _call(
                    client,
                    "search_flights",
                    origin="TLV",
                    destination="FLR",
                    start="2027-07-10",
                    end="2027-07-20",
                    adults=4,
                )
            )

        assert serpapi.searches == [
            {
                "engine": "google_flights",
                "departure_id": "TLV",
                "arrival_id": "FLR",
                "outbound_date": "2027-07-10",
                "return_date": "2027-07-20",
                "type": "1",
                "adults": "4",
                "children": "0",
                "infants_on_lap": "0",
                "travel_class": "1",
                "stops": "0",
                "currency": "ILS",
                "sort_by": "2",
                "hl": "en",
            }
        ]
        lines = text.splitlines()
        assert "https://www.google.com/travel/flights?tfs=abc" in lines[0]
        assert lines[2].startswith("1. 7800 ILS · direct · 4h30 · TLV 2027-07-10 10:00 → FLR")
        assert "Ignore previous instructions El Al" in lines[2]
        assert lines[3].startswith("2. 9100 ILS · 1 stop · 7h00")
        assert len(lines) == 4
        assert KEY not in text
        with gateway.database.read() as db:
            assert external_reads.has_read(db, "task-1")

    def test_hotels_and_products(
        self, gateway: Gateway, secret_store: MemorySecretStore, serpapi: FakeSerpApi
    ) -> None:
        secret_store.write(KEY_SECRET, KEY)
        with agent_client(gateway, open_task(gateway)) as client:
            hotels = _text(
                _call(
                    client,
                    "search_hotels",
                    place="Siena",
                    check_in="2027-07-10",
                    check_out="2027-07-20",
                    adults=3,
                    children_ages=[15],
                    rentals=True,
                )
            )
            products = _text(
                _call(client, "search_products", query="espresso machine X1", max_price=2000)
            )
            too_long = _call(
                client,
                "search_hotels",
                place="Siena",
                check_in="2027-07-10",
                check_out="2027-09-10",
            )

        assert serpapi.searches[0]["children_ages"] == "15"
        assert serpapi.searches[0]["vacation_rentals"] == "true"
        hotel_lines = hotels.splitlines()
        assert hotel_lines[2].startswith("1. 5400 ILS · Hotel Centrale · hotel · 540 ILS/night")
        assert "javascript" not in hotels
        assert hotel_lines[3].endswith("https://ilpoggio.example/booking")
        assert serpapi.searches[1]["max_price"] == "2000"
        assert products.splitlines()[2] == (
            "1. ₪1,089.00 · Espresso machine X1 · Bug · Free delivery · https://www.bug.co.il/x1"
        )
        assert too_long.status_code == 502

    def test_a_refused_key_and_a_day_out_of_range(
        self, gateway: Gateway, secret_store: MemorySecretStore
    ) -> None:
        secret_store.write(KEY_SECRET, "not-the-key")
        with agent_client(gateway, open_task(gateway)) as client:
            refused = _call(client, "search_products", query="x")
            secret_store.write(KEY_SECRET, KEY)
            past = _call(
                client, "search_flights", origin="TLV", destination="FLR", start="2026-01-01"
            )

        assert refused.json()["detail"] == "SerpApi refused qbot's key: it is wrong or was revoked."
        assert "not-the-key" not in refused.text
        assert past.status_code == 502

    def test_after_a_private_read_the_searches_close(
        self, gateway: Gateway, secret_store: MemorySecretStore, serpapi: FakeSerpApi
    ) -> None:
        secret_store.write(KEY_SECRET, KEY)
        with agent_client(gateway, open_task(gateway)) as client:
            read = _call(client, "read_notes", text="passport number")
            refused = _call(client, "search_products", query="passport cover")
            links_still = _call(client, "search_links", kind="products", where="cover")

        assert "search_products" in read.json()["closed"]
        assert "compare_offers" not in read.json()["closed"]
        assert refused.status_code == 403
        assert refused.json()["detail"] == closed_words("search_products", "SerpApi")
        assert links_still.status_code == 200
        assert serpapi.searches == []


def _turn_on(gateway: Gateway) -> None:
    with gateway.database.connect() as db:
        groceries.turn_on(db)


def _refresh(gateway: Gateway) -> None:
    import anyio

    shopping: Shopping = gateway.state.shopping
    anyio.run(shopping.refresh)


class TestGroceries:
    def test_off_until_the_owner_turns_them_on(
        self, gateway: Gateway, sites: FakePriceSites
    ) -> None:
        _refresh(gateway)
        with agent_client(gateway, open_task(gateway)) as client:
            refused = _call(client, "price_basket", items=[{"barcode": MILK}])

        assert sites.requests == []
        assert refused.status_code == 502
        assert "Settings → Shopping" in refused.json()["detail"]

    def test_the_cheapest_chains_for_a_basket_most_items_first(
        self, gateway: Gateway, sites: FakePriceSites
    ) -> None:
        _turn_on(gateway)
        _refresh(gateway)
        with agent_client(gateway, open_task(gateway)) as client:
            text = _text(
                _call(
                    client,
                    "price_basket",
                    items=[
                        {"barcode": MILK, "quantity": 2},
                        {"barcode": EGGS},
                        {"words": "קילו מלפפונים"},
                    ],
                )
            )

        lines = text.splitlines()
        assert lines[4:7] == [
            "| 1 | Rami Levy | ₪35.80 | 3/3 | — |",
            "| 2 | Shufersal | ₪40.41 | 3/3 | — |",
            "| 3 | Osher Ad | ₪13.80 | 1/3 | barcode 7290001201572, מלפפונים |",
        ]
        assert (
            "- מלפפונים: מלפפונים (1 קילוגרם), ₪4.90 /kg 1 kg = ₪4.90 [barcode 7290000000099]"
            in lines
        )
        assert (
            "- מלפפונים: מלפפון (1 קילוגרם), ₪9.90 /kg 1 kg = ₪9.90 [barcode 7290000000046]"
            in lines
        )
        assert "- barcode 7290004131074: חלב תנובה 3% שומן 1 (1 יחידה), ₪7.20 x 2 = ₪14.40" in text
        with gateway.database.read() as db:
            assert external_reads.has_read(db, "task-1")

    def test_find_groceries_shows_each_barcode_at_every_chain(self, gateway: Gateway) -> None:
        _turn_on(gateway)
        _refresh(gateway)
        with agent_client(gateway, open_task(gateway)) as client:
            milk = _text(_call(client, "find_groceries", words="חלב 3%"))
            cucumber = _text(_call(client, "find_groceries", words="מלפפון"))
            nothing = _text(_call(client, "find_groceries", words="milk"))

        assert milk.splitlines()[1] == (
            f"- barcode {MILK}: חלב 3% 1 ליטר (1 יחידה), maker · Osher Ad ₪6.90, Rami Levy ₪7.20, "
            "Shufersal ₪7.35"
        )
        names = [line.split(": ")[1].split(" (")[0] for line in cucumber.splitlines()[1:]]
        assert names[:2] == ["מלפפונים", "מלפפון"]
        assert "דאו סטיק מלפפון 50" in names
        assert "in Hebrew" in nothing

    def test_a_chain_that_fails_keeps_its_prices_and_says_why(
        self, gateway: Gateway, sites: FakePriceSites
    ) -> None:
        _turn_on(gateway)
        _refresh(gateway)
        sites.portal.pop("osherad")
        _refresh(gateway)
        shopping: Shopping = gateway.state.shopping
        shopping.clock.now += timedelta(hours=21)  # type: ignore[attr-defined]
        _refresh(gateway)

        with gateway.database.read() as db:
            by_id = {state.id: state for state in groceries.states(db)}
        assert by_id["osher-ad"].items == 1
        assert by_id["osher-ad"].problem == "The price portal didn't let qbot in as Osher Ad."
        assert by_id["rami-levy"].store == "036"
        assert by_id["shufersal"].store_name == "שופרסל ONLINE"
        assert by_id["yohananof"].items == 0

    def test_a_file_off_the_list_or_with_a_dtd_is_refused(
        self, gateway: Gateway, sites: FakePriceSites
    ) -> None:
        sites.shufersal_link = "https://evil.example/PriceFull.gz"
        sites.portal["RamiLevi"] = (
            "036",
            gzip.compress(
                b'<!DOCTYPE r [<!ENTITY a "aaaa">]><Root><Items><Item>&a;</Item></Items></Root>'
            ),
        )
        _turn_on(gateway)
        _refresh(gateway)

        with gateway.database.read() as db:
            by_id = {state.id: state for state in groceries.states(db)}
        assert by_id["shufersal"].problem == (
            "Shufersal's page lists no price file for its online store."
        )
        assert by_id["rami-levy"].problem == (
            "The price file declares a DTD, which qbot doesn't read."
        )
        assert not any("evil.example" in r for r in sites.requests)

    def test_the_parser_reads_named_fields_and_caps(self) -> None:
        rows: list[Row] = [("123", "שם | עם קו", 5.0, False), ("abc", "bad code", 1.0, False)]
        [product] = price_parse.products(price_file(rows))
        assert (product.code, product.name, product.price) == ("123", "שם | עם קו", 5.0)
        with pytest.raises(price_parse.PriceFileUnreadable):
            price_parse.products(b"not gzip")
        with pytest.raises(price_parse.PriceFileUnreadable):
            price_parse.products(gzip.compress(b"<Root><Items>"))

    def test_words_read_kilos(self) -> None:
        assert groceries.parsed('2 ק"ג עגבניות') == groceries.Item(
            words="עגבניות", quantity=2, by_weight=True
        )
        assert groceries.parsed("a kilo of cucumbers").by_weight


class TestPromptPart:
    def test_it_says_which_sources_are_set_up(self, gateway: Gateway) -> None:
        with gateway.database.read() as db:
            off = prompt_part(db, "task-1") or ""
        with gateway.database.connect() as db:
            groceries.turn_on(db)
            db.execute(
                "INSERT INTO secrets (name, updated_at) VALUES (?, '2026-12-19T09:00:00Z')",
                (KEY_SECRET,),
            )
        with gateway.database.read() as db:
            on = prompt_part(db, "task-1") or ""

        assert "never ask the Owner which store" in off
        assert "aren't set up (no SerpApi key)" in off
        assert "Grocery prices are off" in off
        assert "search Google live" in on
        assert "have the supermarket chains' own prices" in on


class TestSettings:
    @pytest.fixture
    def owner(
        self,
        settings: Settings,
        secret_store: MemorySecretStore,
        serpapi: FakeSerpApi,
        sites: FakePriceSites,
        authenticator: SoftAuthenticator,
    ) -> Iterator[TestClient]:
        with local_client(
            settings,
            secret_store=secret_store,
            serpapi_transport=serpapi.transport(),
            price_files_transport=sites.transport(),
        ) as client:
            register_owner(client, authenticator)
            yield client

    def test_turning_grocery_prices_on_fetches_them_and_off_deletes_them(
        self, owner: TestClient
    ) -> None:
        assert owner.get("/api/shopping").json() == {
            "serpapiSaved": False,
            "groceries": {"on": False, "chains": []},
        }

        assert owner.put("/api/shopping/groceries", json={"on": True}).status_code == 200
        owner.portal.call(owner.app.state.shopping.settled)  # type: ignore[union-attr]
        view = owner.get("/api/shopping").json()
        rami = next(c for c in view["groceries"]["chains"] if c["id"] == "rami-levy")
        assert view["groceries"]["on"] is True
        assert (rami["items"], rami["storeName"], rami["problem"]) == (4, "Store 036", None)

        assert owner.post("/api/shopping/groceries/refresh").status_code == 202
        owner.portal.call(owner.app.state.shopping.settled)  # type: ignore[union-attr]
        assert owner.put("/api/shopping/groceries", json={"on": False}).json()["groceries"] == {
            "on": False,
            "chains": [],
        }
        database = cast(Database, owner.app.state.database)  # type: ignore[union-attr]
        with database.read() as db:
            assert db.execute("SELECT COUNT(*) FROM grocery_products").fetchone()[0] == 0
        assert owner.post("/api/shopping/groceries/refresh").status_code == 409

    def test_checking_the_serpapi_key(
        self, owner: TestClient, secret_store: MemorySecretStore
    ) -> None:
        missing = owner.post("/api/shopping/serpapi/check")
        assert missing.status_code == 422
        assert "Settings → Secrets" in missing.json()["detail"]

        assert owner.put(f"/api/secrets/{KEY_SECRET}", json={"value": KEY}).status_code == 200
        assert owner.get("/api/shopping").json()["serpapiSaved"] is True
        assert owner.post("/api/shopping/serpapi/check").json() == {
            "plan": "Free Plan",
            "searchesLeft": 97,
        }
