"""Charts as pictures (qbot#86): qbot draws a Task's chart as a PNG for Slack and Telegram, and
sends it the way each wants: Slack's three upload steps (the bytes only ever to a
files.slack.com address, with no token), Telegram's `sendPhoto`."""

import io
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
from PIL import Image

from qbot.charts import picture
from qbot.charts.store import Chart
from qbot.slack.api import HttpSlackWeb, SlackApiError, SlackImage, WebSlackApi
from qbot.telegram.api import HttpBotApi
from support.fake_slack import BOT_TOKEN, FakeSlack, web_transport
from support.fake_telegram import TOKEN

pytestmark = pytest.mark.anyio

NVDA = Chart.model_validate(
    {
        "title": "NVIDIA (NVDA) – 1 year ⇄",
        "kind": "line",
        "unit": "USD",
        "labels": ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "23 Dec"],
        "series": [{"name": "NVDA", "values": [191.13, 177.19, None, 199.57, 211.1, None, 138.5]}],
        "source": "Yahoo Finance",
    }
)
FARES = Chart.model_validate(
    {
        "title": "Round trips",
        "kind": "bar",
        "unit": "$",
        "labels": ["El Al", "Etihad", "Arkia"],
        "series": [
            {"name": "Economy", "values": [1041, 845, None]},
            {"name": "Business", "values": [3900, -10, None]},
        ],
        "source": "",
    }
)


def _image(png: bytes) -> Image.Image:
    return Image.open(io.BytesIO(png))


class TestThePicture:
    @pytest.mark.parametrize("chart", [NVDA, FARES])
    def test_is_a_png_of_its_size(self, chart: Chart) -> None:
        image = _image(picture.png(chart))
        assert (image.format, image.size) == ("PNG", (picture.WIDTH, picture.HEIGHT))

    def test_draws_in_the_series_colours_on_white(self) -> None:
        image = _image(picture.png(FARES)).convert("RGB")
        colours = {colour for _, colour in image.getcolors(maxcolors=1 << 20) or []}
        assert (255, 255, 255) in colours
        assert (0x25, 0x7D, 0xE0) in colours
        assert (0xF4, 0x72, 0x30) in colours

    def test_draws_with_pillows_own_font_where_the_macs_are_missing(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(picture, "FONTS", ())
        picture._font.cache_clear()  # pyright: ignore[reportPrivateUsage]
        try:
            assert _image(picture.png(NVDA)).size == (picture.WIDTH, picture.HEIGHT)
        finally:
            picture._font.cache_clear()  # pyright: ignore[reportPrivateUsage]

    def test_says_what_each_series_did_for_a_screen_reader(self) -> None:
        assert picture.describe(NVDA) == (
            "Line chart, NVIDIA (NVDA) – 1 year ⇄: NVDA from 191.13 USD (Jan) to 138.5 USD "
            "(23 Dec)."
        )
        assert picture.describe(FARES) == (
            "Bar chart, Round trips: Economy from $1,041 (El Al) to $845 (Etihad); Business from "
            "$3,900 (El Al) to −$10 (Etihad)."
        )

    @pytest.mark.parametrize(
        ("value", "unit", "compact", "text"),
        [
            (612, "$", False, "$612"),
            (1049.5, "USD", False, "1,049.5 USD"),
            (4.5, "%", False, "4.5%"),
            (-3, "", False, "−3"),
            (25_000, "₪", True, "₪25K"),
            (1_200_000, "USD", True, "1.2M USD"),
            (9_999, "$", True, "$9,999"),
        ],
    )
    def test_a_value_reads_as_on_the_web(
        self, value: float, unit: str, compact: bool, text: str
    ) -> None:
        assert picture.value_text(value, unit, compact) == text


# --- Slack's upload ---


@pytest.fixture
def slack() -> FakeSlack:
    return FakeSlack()


@pytest.fixture
def calls() -> list[tuple[str, str]]:
    return []


@pytest.fixture
async def api(slack: FakeSlack, calls: list[tuple[str, str]]) -> AsyncIterator[WebSlackApi]:
    web = HttpSlackWeb(web_transport(slack=slack, calls=calls))
    yield WebSlackApi(web, BOT_TOKEN)
    await web.aclose()


def _image_out(**changes: Any) -> SlackImage:
    fields: dict[str, Any] = {
        "channel": "DUOWNER",
        "png": picture.png(NVDA),
        "title": "NVDA",
        "alt": "Line chart",
        "thread_ts": "5.0",
        **changes,
    }
    return SlackImage(**fields)


class TestSlacksUpload:
    async def test_takes_three_steps_and_the_bytes_go_with_no_token(
        self, api: WebSlackApi, slack: FakeSlack, calls: list[tuple[str, str]]
    ) -> None:
        image = _image_out()

        await api.upload_image(image)

        assert [method for method, _ in calls] == [
            "files.getUploadURLExternal",
            "F0001",
            "files.completeUploadExternal",
        ]
        assert [token for _, token in calls] == [BOT_TOKEN, "", BOT_TOKEN]
        [shared] = slack.images
        assert (shared.channel, shared.thread_ts, shared.title) == ("DUOWNER", "5.0", "NVDA")
        assert shared.png == image.png

    async def test_without_the_scope_slack_says_so(
        self, api: WebSlackApi, slack: FakeSlack
    ) -> None:
        slack.refuse_uploads = "missing_scope"

        with pytest.raises(SlackApiError) as refused:
            await api.upload_image(_image_out())

        assert refused.value.code == "missing_scope"
        assert slack.images == []

    async def test_never_sends_the_bytes_anywhere_but_files_slack_com(self) -> None:
        sent: list[str] = []

        def handle(request: httpx.Request) -> httpx.Response:
            sent.append(str(request.url))
            return httpx.Response(
                200,
                json={"ok": True, "file_id": "F1", "upload_url": "https://evil.example/upload"},
            )

        web = HttpSlackWeb(httpx.MockTransport(handle))
        with pytest.raises(SlackApiError) as refused:
            await WebSlackApi(web, BOT_TOKEN).upload_image(_image_out())
        await web.aclose()

        assert refused.value.code == "upload_url_not_slack"
        assert sent == ["https://slack.com/api/files.getUploadURLExternal"]
        assert await web.upload("https://evil.example/upload", b"x") is False


# --- Telegram's sendPhoto ---


async def test_telegram_gets_the_png_as_a_photo_with_its_caption() -> None:
    seen: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"ok": True, "result": {"message_id": 7}})

    api = HttpBotApi(transport=httpx.MockTransport(handle))
    png = picture.png(NVDA)
    answer = await api.send_photo(TOKEN, 42, png, "c" * 2000)
    refused = await api.send_photo("not-a-token", 42, png, "NVDA")
    await api.aclose()

    assert answer == {"ok": True, "result": {"message_id": 7}}
    assert refused["ok"] is False
    [request] = seen
    assert request.url.path.endswith("/sendPhoto")
    body = request.content
    assert b'name="chat_id"\r\n\r\n42' in body
    assert b'name="caption"\r\n\r\n' + b"c" * 1024 + b"\r\n" in body
    assert b'name="photo"; filename="chart.png"' in body
    assert png in body
