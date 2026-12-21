"""qbot's shopping tools (qbot#49), served by the gateway:

- `compare_offers`: the agent hands over the offers it found and gets back the 5 cheapest of each
  part as a table, ranked by the app (`qbot.shopping.offers`);
- `search_links`: pre-filled search links for flights, hotels, car hire and products
  (`qbot.shopping.links`), where the Owner sees live prices.
- `search_flights`, `search_hotels`, `search_products`: Google Flights, Hotels and Shopping
  through SerpApi, with the Owner's key, on the app's side (`qbot.shopping.serpapi`);
- `find_groceries` and `price_basket`: the supermarket chains' own prices, which the app keeps
  (`qbot.shopping.groceries`). They read no Owner data and send nothing out: a List's items reach
  them only as the agent passes them, after reading the List with search_notes.

compare_offers and search_links are pure: they read nothing of the Owner's, send nothing out of
qbot and change nothing, so they stay open after a private read. The SerpApi searches are
**outbound** to serpapi.com (ADR-0004), so they close after a private read of another operator's,
and what they return is **external content** (sellers' and hotels' own words): the Task is marked
(`qbot.tasks.external_reads`) before it goes back, as it is for the chains' product names. Each
only reads, so it is safe to run twice.
"""

from datetime import date, timedelta
from typing import Annotated, Literal

from pydantic import Field

from qbot.gateway.operators import mcp_operator
from qbot.gateway.tools import (
    GatewayTool,
    Outbound,
    ToolContext,
    ToolInput,
    ToolRefused,
    ToolResult,
)
from qbot.shopping import groceries, links, results
from qbot.shopping.offers import CURRENCY, LINK, OFFERS_MAX, PARTS_MAX, Offer, comparison
from qbot.shopping.serpapi import SERPAPI, Engine, SerpApi, SerpApiProblem
from qbot.shopping.service import Shopping
from qbot.tasks import external_reads

SERPAPI_ROUTE = Outbound(name="SerpApi", operator=mcp_operator(SERPAPI))
NOT_MARKED = "qbot couldn't note that this Task read search results, so it returns nothing."

Words = Annotated[str, Field(min_length=1, max_length=200)]


class OfferArg(ToolInput):
    part: Annotated[
        str,
        Field(
            min_length=1,
            max_length=40,
            description='What this offer is for, as a short heading: "Flights", "Hotels", '
            '"Car hire", "Milk 3% 1L".',
        ),
    ]
    what: Words
    seller: Annotated[str, Field(min_length=1, max_length=80)]
    price: Annotated[
        float,
        Field(
            gt=0,
            le=100_000_000,
            description="The total for everything asked (every traveller, night or unit), "
            "in `currency`.",
        ),
    ]
    currency: Annotated[
        str, Field(pattern=CURRENCY.pattern, description="ISO 4217: ILS, EUR, USD…")
    ]
    details: Annotated[
        str,
        Field(max_length=300, description="Dates, times, stops, room or car type, conditions."),
    ] = ""
    link: Annotated[
        str | None,
        Field(max_length=2000, pattern=LINK.pattern, description="The offer's https page."),
    ] = None


class CompareOffers(ToolInput):
    title: Annotated[str, Field(min_length=1, max_length=120)]
    offers: Annotated[list[OfferArg], Field(min_length=1, max_length=OFFERS_MAX)]


class SearchLinks(ToolInput):
    kind: Literal["flights", "hotels", "cars", "products"]
    where: Annotated[
        str,
        Field(
            min_length=1,
            max_length=100,
            description="flights: the destination airport code (FLR) or city; hotels and "
            "cars: the place; products: what to search for.",
        ),
    ]
    origin: Annotated[
        str | None,
        Field(min_length=1, max_length=100, description="flights only: where from (TLV)."),
    ] = None
    start: Annotated[date | None, Field(description="The departure, check-in or pick-up day.")] = (
        None
    )
    end: Annotated[date | None, Field(description="The return, check-out or drop-off day.")] = None
    adults: Annotated[int, Field(ge=1, le=9, description="People aged 18 and over.")] = 1
    children_ages: Annotated[
        tuple[Annotated[int, Field(ge=0, le=17)], ...],
        Field(max_length=8, description="One age per child under 18."),
    ] = ()
    rooms: Annotated[int, Field(ge=1, le=8)] = 1


Airport = Annotated[str, Field(pattern=r"^[A-Z]{3}$", description="An IATA code: TLV, FLR.")]
Currency = Annotated[str, Field(pattern=CURRENCY.pattern, description="ISO 4217: ILS, EUR…")]


class SearchFlights(ToolInput):
    origin: Airport
    destination: Airport
    start: Annotated[date, Field(description="The outbound day.")]
    end: Annotated[date | None, Field(description="The return day; one way when left out.")] = None
    adults: Annotated[int, Field(ge=1, le=9, description="Passengers aged 12 and over.")] = 1
    children: Annotated[int, Field(ge=0, le=8, description="Passengers aged 2 to 11.")] = 0
    infants: Annotated[int, Field(ge=0, le=4, description="Under 2, on a lap.")] = 0
    travel_class: Literal["economy", "premium_economy", "business", "first"] = "economy"
    stops: Literal["any", "direct", "one_stop_at_most"] = "any"
    currency: Currency = "ILS"


class SearchHotels(ToolInput):
    place: Annotated[
        str,
        Field(min_length=1, max_length=100, description="Where: a town, region or area."),
    ]
    check_in: date
    check_out: date
    adults: Annotated[int, Field(ge=1, le=12)] = 2
    children_ages: Annotated[
        tuple[Annotated[int, Field(ge=1, le=17)], ...],
        Field(max_length=8, description="One age per child under 18."),
    ] = ()
    rentals: Annotated[
        bool, Field(description="Holiday rentals (apartments, villas) instead of hotels.")
    ] = False
    currency: Currency = "ILS"


class SearchProducts(ToolInput):
    query: Annotated[str, Field(min_length=1, max_length=200)]
    country: Annotated[
        str,
        Field(pattern=r"^[a-z]{2}$", description="Where to buy, as a country code: il, us…"),
    ] = "il"
    min_price: Annotated[float | None, Field(ge=0, le=100_000_000)] = None
    max_price: Annotated[float | None, Field(gt=0, le=100_000_000)] = None


class FindGroceries(ToolInput):
    words: Annotated[
        str,
        Field(
            min_length=1,
            max_length=100,
            description="The product as the chains name it, in Hebrew: חלב 3%, ביצים L, מלפפון.",
        ),
    ]
    limit: Annotated[int, Field(ge=1, le=groceries.FOUND_MAX)] = 10


class BasketItem(ToolInput):
    words: Annotated[
        str | None,
        Field(
            min_length=1,
            max_length=100,
            description="The product in Hebrew (מלפפון, חלב 3% 1 ליטר): with a barcode, what a "
            "chain without that barcode is matched by.",
        ),
    ] = None
    barcode: Annotated[
        str | None,
        Field(pattern=r"^\d{4,14}$", description="The product's barcode, from find_groceries."),
    ] = None
    quantity: Annotated[
        float, Field(gt=0, le=100, description="How many; kilos when `by_weight`.")
    ] = 1
    by_weight: Annotated[bool, Field(description="Sold by the kilo: fruit, vegetables.")] = False


class PriceBasket(ToolInput):
    items: Annotated[list[BasketItem], Field(min_length=1, max_length=60)]


GROCERIES_OFF = (
    "Grocery prices are off: the Owner can turn them on in Settings → Shopping. Until then, "
    "search the chains' websites instead."
)


def _groceries_on(ctx: ToolContext) -> None:
    if not groceries.is_on(ctx.db):
        raise ToolRefused(GROCERIES_OFF)
    external_reads.mark(ctx.db, ctx.task_id, "the supermarkets' price files", ctx.clock())


def _find_groceries(ctx: ToolContext, args: FindGroceries) -> ToolResult:
    _groceries_on(ctx)
    found = groceries.find(ctx.db, args.words, args.limit)
    return ToolResult(text=groceries.found_words(args.words, found))


def _price_basket(ctx: ToolContext, args: PriceBasket) -> ToolResult:
    items: list[groceries.Item] = []
    for arg in args.items:
        if arg.words is None and arg.barcode is None:
            raise ToolRefused("Each item needs `words` or a `barcode`.")
        if arg.barcode is None and arg.words is not None:
            items.append(groceries.parsed(arg.words, arg.quantity, arg.by_weight))
        else:
            items.append(groceries.Item(arg.words, arg.barcode, arg.quantity, arg.by_weight))
    _groceries_on(ctx)
    return ToolResult(text=groceries.basket_words(groceries.price(ctx.db, items), len(items)))


def _shopping(ctx: ToolContext) -> Shopping:
    shopping: Shopping = ctx.state.shopping
    return shopping


async def _searched(ctx: ToolContext, engine: Engine, params: dict[str, str]) -> dict[str, object]:
    shopping = _shopping(ctx)
    serpapi: SerpApi = shopping.serpapi
    try:
        body = await serpapi.search(engine, params)
    except SerpApiProblem as problem:
        raise ToolRefused(problem.words) from None
    try:
        async with (ctx.database or shopping.database).transaction() as db:
            external_reads.mark(db, ctx.task_id, "Google results through SerpApi", ctx.clock())
    except Exception as error:
        raise ToolRefused(NOT_MARKED) from error
    return body


def _soon(day: date, what: str, ctx: ToolContext) -> None:
    today = ctx.clock().date()
    if not today - timedelta(days=1) <= day <= today + timedelta(days=330):
        raise ToolRefused(f"{what} is from today to about 11 months ahead.")


async def _flights(ctx: ToolContext, args: SearchFlights) -> ToolResult:
    _soon(args.start, "`start`", ctx)
    if args.end is not None and not args.start <= args.end:
        raise ToolRefused("`end` is on or after `start`.")
    params = {
        "departure_id": args.origin,
        "arrival_id": args.destination,
        "outbound_date": args.start.isoformat(),
        "type": "1" if args.end is not None else "2",
        "adults": str(args.adults),
        "children": str(args.children),
        "infants_on_lap": str(args.infants),
        "travel_class": str(
            ["economy", "premium_economy", "business", "first"].index(args.travel_class) + 1
        ),
        "stops": {"any": "0", "direct": "1", "one_stop_at_most": "2"}[args.stops],
        "currency": args.currency,
        "sort_by": "2",
        "hl": "en",
    }
    if args.end is not None:
        params["return_date"] = args.end.isoformat()
    body = await _searched(ctx, "google_flights", params)
    return ToolResult(text=results.flights(body, args.currency))


async def _hotels(ctx: ToolContext, args: SearchHotels) -> ToolResult:
    _soon(args.check_in, "`check_in`", ctx)
    if not args.check_in < args.check_out <= args.check_in + timedelta(days=30):
        raise ToolRefused("`check_out` is 1 to 30 nights after `check_in`.")
    params = {
        "q": args.place,
        "check_in_date": args.check_in.isoformat(),
        "check_out_date": args.check_out.isoformat(),
        "adults": str(args.adults),
        "children": str(len(args.children_ages)),
        "currency": args.currency,
        "sort_by": "3",
        "hl": "en",
    }
    if args.children_ages:
        params["children_ages"] = ",".join(str(age) for age in args.children_ages)
    if args.rentals:
        params["vacation_rentals"] = "true"
    body = await _searched(ctx, "google_hotels", params)
    return ToolResult(text=results.hotels(body, args.currency))


async def _products(ctx: ToolContext, args: SearchProducts) -> ToolResult:
    params = {"q": args.query, "gl": args.country, "hl": "en", "sort_by": "1"}
    if args.min_price is not None:
        params["min_price"] = f"{args.min_price:g}"
    if args.max_price is not None:
        params["max_price"] = f"{args.max_price:g}"
    body = await _searched(ctx, "google_shopping", params)
    return ToolResult(text=results.products(body))


COMPARE_DESCRIPTION = (
    "Rank offers you found and get the 5 cheapest of each part as a Markdown table, to put in "
    "your answer as it is. Use it whenever the Owner wants the cheapest of something: groceries, "
    "a product, flights, hotels, car hire. Search first (search_products, search_flights, "
    "search_hotels, price_basket, web search), then pass every offer you found, each with its "
    "total price for what was asked (all travellers, all nights) and its https link. Offers in "
    "different currencies are ranked apart."
)

LINKS_DESCRIPTION = (
    "Pre-filled search links where the Owner sees live prices themselves: flights (Google "
    "Flights, Skyscanner), hotels (Google Hotels, Booking.com), cars (car hire on Kayak and "
    "Google) and products (Google Shopping, Zap, Amazon, eBay, AliExpress). Add them under a "
    "comparison so the Owner can check the prices, or when nothing better can be searched. "
    "Flights, hotels and cars need `start`; an airport code (TLV, FLR) gives more links."
)


def _compare(ctx: ToolContext, args: CompareOffers) -> ToolResult:
    offers = [
        Offer(o.part, o.what, o.seller, o.price, o.currency, o.details, o.link) for o in args.offers
    ]
    if len({o.part.casefold() for o in offers}) > PARTS_MAX:
        raise ToolRefused(f"At most {PARTS_MAX} parts in one comparison: split it in two.")
    return ToolResult(text=comparison(args.title, offers))


def _trip(args: SearchLinks) -> links.Trip:
    if args.start is None:
        raise ToolRefused(f"{args.kind.capitalize()} links need `start`, the first day.")
    if args.end is not None and not args.start <= args.end <= args.start + timedelta(days=365):
        raise ToolRefused("`end` is on or after `start`, within a year of it.")
    return links.Trip(args.start, args.end, args.adults, args.children_ages, args.rooms)


def _links(ctx: ToolContext, args: SearchLinks) -> ToolResult:
    match args.kind:
        case "flights":
            if args.origin is None:
                raise ToolRefused("Flight links need `origin`, where the flight leaves from.")
            found = links.flights(args.origin, args.where, _trip(args))
        case "hotels":
            found = links.hotels(args.where, _trip(args))
        case "cars":
            found = links.cars(args.where, _trip(args))
        case "products":
            found = links.products(args.where)
    title = f"Search links for {args.kind} ({args.where}): live prices, opened by the Owner."
    return ToolResult(text=links.words(title, found))


SEARCH_NOTE = (
    " Prices are live from Google, with the Owner's SerpApi key; each call is one search of "
    "their monthly allowance, so search once per question and pass what you found to "
    "compare_offers."
)

tools = [
    GatewayTool(
        name="compare_offers",
        description=COMPARE_DESCRIPTION,
        step="Comparing offers",
        input=CompareOffers,
        run=_compare,
        max_calls_per_task=10,
    ),
    GatewayTool(
        name="search_links",
        description=LINKS_DESCRIPTION,
        step="Making search links",
        input=SearchLinks,
        run=_links,
        max_calls_per_task=20,
    ),
    GatewayTool(
        name="search_flights",
        description="Search Google Flights for the cheapest flights between two airports, for "
        "every passenger, round trip when `end` is given. Use airport codes (TLV, FLR; for a "
        "region, its main airports, one search each)." + SEARCH_NOTE,
        step="Searching Google Flights",
        input=SearchFlights,
        run=_flights,
        max_calls_per_task=8,
        outbound=SERPAPI_ROUTE,
    ),
    GatewayTool(
        name="search_hotels",
        description="Search Google Hotels for the cheapest stays in a place, the total for the "
        "whole stay. Set `rentals` for apartments and villas, which often suit a family better."
        + SEARCH_NOTE,
        step="Searching Google Hotels",
        input=SearchHotels,
        run=_hotels,
        max_calls_per_task=8,
        outbound=SERPAPI_ROUTE,
    ),
    GatewayTool(
        name="search_products",
        description="Search Google Shopping for a product's cheapest sellers in a country. Not "
        "for groceries at supermarkets (find_groceries and price_basket)." + SEARCH_NOTE,
        step="Searching Google Shopping",
        input=SearchProducts,
        run=_products,
        max_calls_per_task=8,
        outbound=SERPAPI_ROUTE,
    ),
    GatewayTool(
        name="find_groceries",
        description="Find groceries in the Israeli supermarket chains' own price files: each "
        "product's barcode, name, size and price at every chain that sells it. Names are in "
        "Hebrew, so search in Hebrew, singular. Use it to pick the exact product (the Owner's "
        "brand and size) before price_basket.",
        step="Looking up grocery prices",
        input=FindGroceries,
        run=_find_groceries,
        max_calls_per_task=40,
    ),
    GatewayTool(
        name="price_basket",
        description="Price a grocery basket at every Israeli supermarket chain qbot has prices "
        "for, and get the 5 cheapest chains: each one's total, what it lacks, and the product "
        "and price picked for each item, as a table to put in your answer. Give a barcode for "
        "packaged products (the same at every chain; a List item like `milk: 7290004131074` "
        "pins one) with Hebrew words too, for a chain that doesn't sell that barcode, and Hebrew "
        "words with `by_weight` for produce. For the Owner's List, read it "
        "with search_notes first and pass its items.",
        step="Pricing the basket",
        input=PriceBasket,
        run=_price_basket,
        max_calls_per_task=10,
        max_result_chars=40_000,
    ),
]
