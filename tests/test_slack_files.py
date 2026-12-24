"""Files on a Slack message (qbot#100): they reach its Task or its Note, only the Owner's are ever
read, one that can't be read is answered, and the bot token goes to Slack's own host alone."""

from collections.abc import Callable, Iterator
from typing import Any

import httpx
import pytest

from qbot.settings import Settings
from qbot.slack.api import HttpSlackWeb, SlackApiError, WebSlackApi
from qbot.tasks.runner import InProcessAgentRunner
from support.agents import TalkingModels
from support.authenticator import SoftAuthenticator
from support.clients import FakeClock, local_client, register_owner
from support.fake_slack import BOT_TOKEN, BOT_USER, OWNER, STRANGER, dm, mention, with_files
from support.media import JPEG, OGG, PNG
from test_slack import SlackApp

MB = 1024 * 1024


@pytest.fixture
def models() -> TalkingModels:
    return TalkingModels()


@pytest.fixture
def slack_app(
    settings: Settings, clock: FakeClock, models: TalkingModels, authenticator: SoftAuthenticator
) -> Iterator[SlackApp]:
    with local_client(
        settings, clock=clock, agent_runner=lambda gateway: InProcessAgentRunner(gateway, models)
    ) as client:
        register_owner(client, authenticator)
        made = SlackApp(client, clock)
        made.claim()
        yield made
        client.portal.call(made.surface.aclose)  # pyright: ignore[reportOptionalMemberAccess]


def replies(app: SlackApp, thread_ts: str, channel: str = f"D{OWNER}") -> list[str]:
    return [m.words for m in app.slack.in_thread(channel, thread_ts)]


class TestTasks:
    @pytest.mark.parametrize("event", [dm, mention])
    def test_a_file_goes_with_the_message_to_its_task(
        self, slack_app: SlackApp, models: TalkingModels, event: Callable[..., dict[str, object]]
    ) -> None:
        photo = slack_app.slack.file("menu.png", "image/png", PNG)
        slack_app.send(with_files(event("What's this?", "5.0"), photo))

        slack_app.message("qbot: Answer to What's this?")
        assert "menu.png" in "\n".join(models.sent("What's this?"))
        assert slack_app.slack.downloads == [photo["url_private"]]

    def test_a_dm_that_mentions_qbot_brings_its_file_too(
        self, slack_app: SlackApp, models: TalkingModels
    ) -> None:
        photo = slack_app.slack.file("menu.png", "image/png", PNG)
        event = with_files(dm(f"<@{BOT_USER}> What's this?", "5.0"), photo)
        slack_app.send(event, bot_user_id=BOT_USER)

        slack_app.message("qbot: Answer to What's this?")
        assert "menu.png" in "\n".join(models.sent("What's this?"))

    def test_a_reply_also_sent_to_the_dm_brings_its_file_too(
        self, slack_app: SlackApp, models: TalkingModels
    ) -> None:
        photo = slack_app.slack.file("menu.png", "image/png", PNG)
        reply = with_files(dm("What's this?", "5.0", thread_ts="4.0"), photo)
        slack_app.send({**reply, "subtype": "thread_broadcast"})

        slack_app.message("qbot: Answer to What's this?")
        assert "menu.png" in "\n".join(models.sent("What's this?"))

    def test_files_with_no_words_are_asked_about(self, slack_app: SlackApp) -> None:
        files = [slack_app.slack.file(f"{n}.jpg", "image/jpeg", JPEG) for n in range(2)]
        slack_app.send(with_files(dm("", "5.0"), *files))

        slack_app.message("qbot: Answer to Here are some files.")
        assert len(slack_app.slack.downloads) == 2

    def test_a_slack_connect_file_is_looked_up_first(self, slack_app: SlackApp) -> None:
        photo = slack_app.slack.file("menu.png", "image/png", PNG)
        shared = {"id": photo["id"], "mode": "file_access", "file_access": "check_file_info"}
        slack_app.send(with_files(dm("What's this?", "5.0"), shared))

        slack_app.message("qbot: Answer to What's this?")
        assert slack_app.slack.downloads == [photo["url_private"]]


class TestNotes:
    def test_a_note_is_saved_with_its_files_naming_one_it_cant_hold(
        self, slack_app: SlackApp
    ) -> None:
        photo = slack_app.slack.file("receipt.jpg", "image/jpeg", JPEG)
        voice = slack_app.slack.file("memo.ogg", "audio/ogg", OGG)
        pdf = slack_app.slack.file("bill.pdf", "application/pdf", b"%PDF-1.7")
        slack_app.send(with_files(dm("note Receipt", "5.0"), photo, voice, pdf))

        [reply] = replies(slack_app, "5.0")
        assert reply.startswith("Saved note: Receipt\nIt doesn't hold bill.pdf: ")
        [note] = slack_app.client.get("/api/notes").json()["notes"]
        assert [a["name"] for a in note["attachments"]] == ["receipt.jpg", "memo.ogg"]

    def test_a_note_whose_file_cant_be_read_isnt_saved(self, slack_app: SlackApp) -> None:
        photo = slack_app.slack.file("receipt.jpg", "image/jpeg", JPEG)
        slack_app.slack.sent_files.clear()
        slack_app.send(with_files(dm("note Receipt", "5.0"), photo))

        assert replies(slack_app, "5.0") == [
            "Couldn't read receipt.jpg from Slack (http_404). Send it again, or add it to a Note "
            "in qbot's Notes."
        ]
        assert slack_app.client.get("/api/notes").json()["notes"] == []

    def test_a_dm_that_mentions_qbot_saves_one_even_before_qbot_knows_its_own_id(
        self, slack_app: SlackApp
    ) -> None:
        photo = slack_app.slack.file("receipt.jpg", "image/jpeg", JPEG)
        slack_app.send(with_files(dm(f"<@{BOT_USER}> note Receipt", "5.0"), photo))

        assert replies(slack_app, "5.0") == ["Saved note: Receipt"]


class TestRefusals:
    def test_only_the_owners_files_are_ever_read(self, slack_app: SlackApp) -> None:
        photo = slack_app.slack.file("menu.png", "image/png", PNG)
        slack_app.send(with_files(dm("What's this?", "5.0", user=STRANGER), photo))
        slack_app.send(with_files(mention("note this", "6.0", user=STRANGER), photo))

        assert replies(slack_app, "5.0", f"D{STRANGER}") == ["Only qbot's owner can ask qbot."]
        assert replies(slack_app, "6.0", "CTEAM") == ["Only qbot's owner can ask qbot."]
        assert slack_app.slack.downloads == []

    def test_a_file_qbot_doesnt_take_is_refused_before_it_is_downloaded(
        self, slack_app: SlackApp
    ) -> None:
        slack = slack_app.slack
        kept_elsewhere = slack.file("plan", "text/plain", b"x", is_external=True)
        kept_elsewhere["url_private"] = "https://drive.example/plan"
        big = [slack.file(f"{n}.mp4", "video/mp4", b"x", size=13 * MB) for n in range(2)]
        many = [slack.file(f"{n}.png", "image/png", PNG) for n in range(11)]
        no_files: list[dict[str, Any]] = []
        nameless: list[dict[str, Any]] = [{}]
        for ts, files, said in (
            ("1.0", [slack.file("a.pdf", "application/pdf", b"%PDF")], "a.pdf is an unsupported"),
            ("2.0", [kept_elsewhere], "plan is kept outside Slack, so I can't read it."),
            ("3.0", big, "The files on one message can be at most 25 MB together."),
            ("4.0", many, "A message can carry at most 10 files."),
            ("5.0", nameless, "Couldn't read your file from Slack (file_not_found)."),
            ("6.0", no_files, "Couldn't read your file from Slack (file_not_found)."),
        ):
            slack_app.send(with_files(dm("What's this?", ts), *files))
            [reply] = replies(slack_app, ts)
            assert reply.startswith(said)

        assert slack.downloads == []
        assert slack_app.client.get("/api/tasks").json() == []

    def test_a_file_whose_contents_dont_match_its_type_is_refused(
        self, slack_app: SlackApp
    ) -> None:
        fake = slack_app.slack.file("menu.png", "image/png", b"<html>")
        slack_app.send(with_files(dm("What's this?", "5.0"), fake))

        [reply] = replies(slack_app, "5.0")
        assert reply.startswith("menu.png isn't a image/png file")
        assert slack_app.client.get("/api/tasks").json() == []

    def test_audio_with_no_words_is_refused_politely(self, slack_app: SlackApp) -> None:
        clip = slack_app.slack.file("clip.webm", "audio/webm", b"x", subtype="slack_audio")
        slack_app.send(with_files(dm("", "5.0"), clip))

        assert replies(slack_app, "5.0") == [
            "I can't listen to audio yet, so send it as text, or save it with `note`."
        ]

    def test_a_command_says_it_did_without_the_files(self, slack_app: SlackApp) -> None:
        photo = slack_app.slack.file("milk.png", "image/png", PNG)
        slack_app.send(with_files(dm("list groceries: milk", "5.0"), photo))

        assert "I did that without the files on your message" in replies(slack_app, "5.0")[-1]
        assert slack_app.slack.downloads == []

    def test_without_files_read_the_owner_is_told_there_and_in_settings(
        self, slack_app: SlackApp
    ) -> None:
        photo = slack_app.slack.file("menu.png", "image/png", PNG)
        slack_app.slack.refuse_files = "missing_scope"
        slack_app.send(with_files(dm("What's this?", "5.0"), photo))

        [reply] = replies(slack_app, "5.0")
        assert "lacks the files:read scope" in reply
        problem = slack_app.client.get("/api/slack").json()["filesProblem"]
        assert "add files:read to the Bot Token Scopes and reinstall" in problem

        # Once it is added, the next file that is read clears it.
        slack_app.slack.refuse_files = None
        slack_app.send(with_files(dm("And now?", "6.0"), photo))
        slack_app.message("qbot: Answer to And now?")
        assert slack_app.client.get("/api/slack").json()["filesProblem"] is None


class TestDownloading:
    """The real client on a fake transport."""

    pytestmark = pytest.mark.anyio
    url = "https://files.slack.com/files-pri/T0-F1/menu.png"

    async def _download(
        self, answer: httpx.Response, url: str = url, limit: int = 100
    ) -> tuple[bytes | str, list[httpx.Request]]:
        requests: list[httpx.Request] = []

        def handle(request: httpx.Request) -> httpx.Response:
            requests.append(request)
            return answer

        web = HttpSlackWeb(httpx.MockTransport(handle))
        try:
            return await WebSlackApi(web, BOT_TOKEN).download(url, limit), requests
        except SlackApiError as error:
            return error.code, requests
        finally:
            await web.aclose()

    async def test_the_token_goes_in_the_header(self) -> None:
        got, [request] = await self._download(httpx.Response(200, content=PNG))
        assert got == PNG
        assert str(request.url) == self.url
        assert request.headers["Authorization"] == f"Bearer {BOT_TOKEN}"

    @pytest.mark.parametrize(
        "url",
        [
            "https://evil.example/files-pri/x",
            "http://files.slack.com/x",
            "https://files.slack.com.evil.example/x",
            "https://files.slack.com@evil.example/x",
            "",
        ],
    )
    async def test_no_other_address_is_asked(self, url: str) -> None:
        got, requests = await self._download(httpx.Response(200, content=PNG), url)
        assert (got, requests) == ("file_url_not_slack", [])

    async def test_a_redirect_is_not_followed(self) -> None:
        away = httpx.Response(302, headers={"Location": "https://evil.example/"})
        got, requests = await self._download(away)
        assert (got, len(requests)) == ("http_302", 1)

    async def test_a_page_isnt_taken_for_the_file(self) -> None:
        got, _ = await self._download(httpx.Response(200, html="<p>Sign in</p>"))
        assert got == "not_a_file"

    async def test_it_stops_at_the_limit_whatever_slack_said_the_size_was(self) -> None:
        got, _ = await self._download(httpx.Response(200, content=b"x" * 101))
        assert got == "too_large"
