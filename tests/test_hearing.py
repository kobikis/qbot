"""Hearing the Owner's recordings (qbot#96), on fakes: a recording in Slack, Telegram or web chat
becomes the words of a question, shown to the Owner, and never a command; only what the Owner
recorded is heard; the container that opens one is locked down; the transcriber's process is
stopped when idle. The real thing is `tests/test_hearing_real.py`."""

import asyncio
import base64
import hashlib
import json
import sys
from collections.abc import Iterator, Sequence
from pathlib import Path

import httpx
import pytest

from qbot.container.docker import DockerError
from qbot.hearing import setup
from qbot.hearing.container import (
    DOCKER_DOWN,
    HEARING_CODE_LABEL,
    IMAGE_MISSING,
    STALE_IMAGE,
    Unpacker,
    unpack_run_args,
)
from qbot.hearing.hearing import (
    FAILED,
    MAX_FILE,
    NOT_SET_UP,
    NOTHING_HEARD,
    TOO_LARGE,
    TOO_LONG,
    UNREADABLE,
    CantHear,
    Heard,
    Hearing,
)
from qbot.hearing.whisper import Whisper
from qbot.settings import Settings
from qbot.surfaces.words import CANT_LISTEN, heard_words
from qbot.tasks.runner import InProcessAgentRunner
from support.agents import TalkingModels
from support.authenticator import SoftAuthenticator
from support.clients import FakeClock, local_client, register_owner
from support.fake_hearing import FakeHearing
from support.fake_slack import OWNER, STRANGER, dm, with_files
from support.fake_telegram import OWNER as PHONE_OWNER
from support.fake_telegram import FakeFile
from support.media import OGG, PNG
from test_slack import SlackApp
from test_telegram import Phone, eventually

CLIP = b"a clip"
DENTIST = "Remind me to call the dentist"


@pytest.fixture
def models() -> TalkingModels:
    return TalkingModels()


@pytest.fixture
def ears() -> FakeHearing:
    return FakeHearing({CLIP: DENTIST, OGG: DENTIST})


class TestSlack:
    @pytest.fixture
    def slack_app(
        self,
        settings: Settings,
        clock: FakeClock,
        models: TalkingModels,
        authenticator: SoftAuthenticator,
        ears: FakeHearing,
    ) -> Iterator[SlackApp]:
        with local_client(
            settings,
            clock=clock,
            hearing=ears,
            agent_runner=lambda gateway: InProcessAgentRunner(gateway, models),
        ) as client:
            register_owner(client, authenticator)
            made = SlackApp(client, clock)
            made.claim()
            yield made
            client.portal.call(made.surface.aclose)  # pyright: ignore[reportOptionalMemberAccess]

    @staticmethod
    def clip(app: SlackApp, *, user: str = OWNER) -> dict[str, object]:
        return app.slack.file("clip.m4a", "audio/mp4", CLIP, subtype="slack_audio", user=user)

    @staticmethod
    def replies(app: SlackApp) -> list[str]:
        return [m.words for m in app.slack.in_thread(f"D{OWNER}", "5.0")]

    def test_a_clip_is_shown_as_heard_then_answered(self, slack_app: SlackApp) -> None:
        slack_app.send(with_files(dm("", "5.0"), self.clip(slack_app)))

        slack_app.message(f"qbot: Answer to {DENTIST}")
        assert self.replies(slack_app)[0] == f"Heard: “{DENTIST}”"
        [task] = slack_app.client.get("/api/tasks").json()
        assert task["text"] == DENTIST

    def test_typed_words_and_a_picture_go_with_it(
        self, slack_app: SlackApp, models: TalkingModels
    ) -> None:
        photo = slack_app.slack.file("card.png", "image/png", PNG)
        slack_app.send(with_files(dm("About this card:", "5.0"), self.clip(slack_app), photo))

        slack_app.message("qbot: Answer to About this card:")
        [task] = slack_app.client.get("/api/tasks").json()
        assert task["text"] == f"About this card:\n\n{DENTIST}"
        sent = "\n".join(models.sent(task["text"]))
        assert "card.png" in sent
        assert "clip.m4a" not in sent

    def test_words_said_aloud_are_never_a_command(
        self, slack_app: SlackApp, ears: FakeHearing
    ) -> None:
        ears.says[CLIP] = "todo call the bank"
        slack_app.send(with_files(dm("", "5.0"), self.clip(slack_app)))

        slack_app.message("qbot: Answer to todo call the bank")
        assert slack_app.client.get("/api/todos").json()["open"] == []

    def test_a_clip_someone_else_recorded_isnt_heard(
        self, slack_app: SlackApp, ears: FakeHearing
    ) -> None:
        slack_app.send(with_files(dm("", "5.0"), self.clip(slack_app, user=STRANGER)))

        assert self.replies(slack_app) == [CANT_LISTEN]
        assert ears.heard == []

    def test_one_that_cant_be_heard_says_why_and_starts_nothing(
        self, slack_app: SlackApp, ears: FakeHearing
    ) -> None:
        ears.refusal = NOT_SET_UP
        slack_app.send(with_files(dm("", "5.0"), self.clip(slack_app)))

        [reply] = self.replies(slack_app)
        assert reply.startswith("I can't listen to recordings yet.")
        assert slack_app.client.get("/api/tasks").json() == []

    def test_a_note_keeps_the_clip_itself(self, slack_app: SlackApp, ears: FakeHearing) -> None:
        clip = slack_app.slack.file("clip.ogg", "audio/ogg", OGG, subtype="slack_audio", user=OWNER)
        slack_app.send(with_files(dm("note Idea", "5.0"), clip))

        assert self.replies(slack_app) == ["Saved note: Idea"]
        [note] = slack_app.client.get("/api/notes").json()["notes"]
        assert [a["name"] for a in note["attachments"]] == ["clip.ogg"]
        assert ears.heard == []


class TestTelegram:
    @pytest.fixture
    def phone(
        self,
        settings: Settings,
        authenticator: SoftAuthenticator,
        models: TalkingModels,
        ears: FakeHearing,
    ) -> Iterator[Phone]:
        opened = Phone(settings, authenticator, models, hearing=ears)
        yield opened
        opened.close()

    def test_a_voice_message_is_shown_as_heard_then_answered(self, phone: Phone) -> None:
        phone.telegram.file(PHONE_OWNER, FakeFile("voice", OGG))

        eventually(lambda: any(t.startswith(f"Answer to {DENTIST}") for t in phone.to_owner()))
        assert phone.to_owner()[0] == f"Heard: “{DENTIST}”"
        assert phone.task(DENTIST)["status"] == "done"

    def test_words_said_aloud_are_never_a_command(self, phone: Phone, ears: FakeHearing) -> None:
        ears.says[OGG] = "todo call the bank"
        phone.telegram.file(PHONE_OWNER, FakeFile("voice", OGG))

        eventually(lambda: any(t.startswith("Answer to todo call") for t in phone.to_owner()))
        assert phone.client.get("/api/todos").json()["open"] == []

    def test_a_forwarded_voice_message_isnt_heard(self, phone: Phone, ears: FakeHearing) -> None:
        phone.telegram.file(PHONE_OWNER, FakeFile("voice", OGG, forwarded=True))

        eventually(lambda: phone.to_owner() == [CANT_LISTEN])
        assert ears.heard == []

    def test_one_that_cant_be_heard_says_why_and_starts_nothing(
        self, phone: Phone, ears: FakeHearing
    ) -> None:
        ears.refusal = TOO_LONG
        phone.telegram.file(PHONE_OWNER, FakeFile("voice", OGG))

        eventually(lambda: phone.to_owner() == [TOO_LONG])
        assert phone.client.get("/api/tasks").json() == []


class TestWebChat:
    def test_a_recording_comes_back_as_words_and_starts_nothing(
        self, settings: Settings, authenticator: SoftAuthenticator, ears: FakeHearing
    ) -> None:
        with local_client(settings, hearing=ears) as client:
            sent = {"data": base64.b64encode(CLIP).decode()}
            assert client.post("/api/hearing", json=sent).status_code == 401
            register_owner(client, authenticator)

            assert client.post("/api/hearing", json=sent).json() == {"text": DENTIST}
            assert client.get("/api/tasks").json() == []

            ears.refusal = NOTHING_HEARD
            refused = client.post("/api/hearing", json=sent)
            assert (refused.status_code, refused.json()["detail"]) == (422, NOTHING_HEARD)
            assert client.post("/api/hearing", json={"data": "not base64!"}).status_code == 422


def test_what_was_heard_is_shown_at_most_so_long() -> None:
    assert len(heard_words("word " * 2000)) < 1600
    assert heard_words("word " * 2000).endswith("…”")


# --- The two steps ---


class Writes:
    """A transcriber that writes down the same words each time."""

    def __init__(self, text: str) -> None:
        self.text = text
        self.sounds: list[bytes] = []

    async def write_down(self, sound: bytes) -> Heard:
        self.sounds.append(sound)
        return Heard(text=self.text, language="en")

    async def aclose(self) -> None:
        pass


async def _as_it_is(recording: bytes) -> bytes:
    return recording


@pytest.mark.anyio
class TestHearing:
    async def test_the_words_come_back_without_hidden_characters(self) -> None:
        hearing = Hearing(unpack=_as_it_is, transcriber=Writes(" call\u202e the\x00 bank "))
        assert (await hearing.hear(CLIP)).text == "call the bank"

    async def test_silence_and_a_large_file_are_refused(self) -> None:
        silent = Writes(" ")
        hearing = Hearing(unpack=_as_it_is, transcriber=silent)
        with pytest.raises(CantHear, match="couldn't hear any words"):
            await hearing.hear(CLIP)
        with pytest.raises(CantHear) as refused:
            await hearing.hear(bytes(MAX_FILE + 1))
        assert str(refused.value) == TOO_LARGE
        assert silent.sounds == [CLIP]


class FakeDocker:
    def __init__(self, label: str | None = "today", *, running: bool = True) -> None:
        self.label = label
        self.running = running
        self.result: tuple[int, bytes] = (0, b"\x00\x01")
        self.runs: list[list[str]] = []

    async def cli(self, args: Sequence[str]) -> str:
        if not self.running or (args[0] == "image" and self.label is None):
            raise DockerError("no")
        return json.dumps({HEARING_CODE_LABEL: self.label}) if args[0] == "image" else ""

    async def run(self, args: Sequence[str], data: bytes, limit: int) -> tuple[int, bytes]:
        self.runs.append(list(args))
        return self.result

    def unpacker(self) -> Unpacker:
        return Unpacker(docker=self.cli, run=self.run, code_hash=lambda: "today")


@pytest.mark.anyio
class TestOpeningOne:
    async def test_it_is_opened_with_no_network_file_env_or_privilege(self) -> None:
        docker = FakeDocker()
        assert await docker.unpacker()(CLIP) == b"\x00\x01"

        [args] = docker.runs
        assert args == unpack_run_args(args[args.index("--name") + 1])
        assert args[args.index("--network") + 1] == "none"
        assert args[args.index("--cap-drop") + 1] == "ALL"
        assert args[args.index("--user") + 1] == "10003:10003"
        assert {"--read-only", "--rm", "no-new-privileges", "--memory", "--pids-limit"} <= {*args}
        assert not {"-v", "--volume", "--mount", "-e", "--env", "-p", "--publish"} & {*args}

    @pytest.mark.parametrize(
        ("result", "why"),
        [
            ((3, b""), UNREADABLE),
            ((4, b""), TOO_LONG),
            ((137, b""), FAILED),
            ((0, b""), UNREADABLE),
            ((0, b"odd"), UNREADABLE),
        ],
    )
    async def test_each_way_it_fails_has_its_words(
        self, result: tuple[int, bytes], why: str
    ) -> None:
        docker = FakeDocker()
        docker.result = result
        with pytest.raises(CantHear) as refused:
            await docker.unpacker()(CLIP)
        assert str(refused.value) == why

    @pytest.mark.parametrize(
        ("docker", "why"),
        [
            (FakeDocker(running=False), DOCKER_DOWN),
            (FakeDocker(label=None), IMAGE_MISSING),
            (FakeDocker(label="yesterday"), STALE_IMAGE),
        ],
    )
    async def test_without_todays_image_nothing_runs(self, docker: FakeDocker, why: str) -> None:
        with pytest.raises(CantHear) as refused:
            await docker.unpacker()(CLIP)
        assert str(refused.value) == why
        assert docker.runs == []


# Answers each recording with its size; one of a single sample gets something else.
WORKER = """
import json, struct, sys
while len(header := sys.stdin.buffer.read(4)) == 4:
    size = len(sys.stdin.buffer.read(struct.unpack(">I", header)[0]))
    print("junk" if size == 2 else json.dumps({"language": "he", "text": f"{size} bytes"}))
    sys.stdout.flush()
"""


class Workers:
    def __init__(self) -> None:
        self.started: list[asyncio.subprocess.Process] = []

    async def __call__(self, home: Path) -> asyncio.subprocess.Process:
        process = await asyncio.create_subprocess_exec(
            sys.executable,
            "-c",
            WORKER,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
        )
        self.started.append(process)
        return process


@pytest.mark.anyio
class TestTheTranscriber:
    async def test_one_process_hears_each_in_turn_and_stops_when_idle(self, tmp_path: Path) -> None:
        workers = Workers()
        whisper = Whisper(tmp_path, spawn=workers, ready=lambda _: True, idle_seconds=0.2)
        heard = await asyncio.gather(whisper.write_down(bytes(4)), whisper.write_down(bytes(6)))
        assert [h.text for h in heard] == ["4 bytes", "6 bytes"]
        [process] = workers.started

        await asyncio.wait_for(process.wait(), timeout=5)
        assert (await whisper.write_down(bytes(8))).text == "8 bytes"
        assert len(workers.started) == 2
        await whisper.aclose()
        assert workers.started[1].returncode is not None

    async def test_an_answer_that_isnt_one_is_refused_and_the_process_replaced(
        self, tmp_path: Path
    ) -> None:
        workers = Workers()
        whisper = Whisper(tmp_path, spawn=workers, ready=lambda _: True)
        with pytest.raises(CantHear) as refused:
            await whisper.write_down(bytes(2))
        assert str(refused.value) == FAILED
        assert (await whisper.write_down(bytes(4))).text == "4 bytes"
        assert len(workers.started) == 2
        await whisper.aclose()

    async def test_before_its_setup_it_says_how(self, tmp_path: Path) -> None:
        with pytest.raises(CantHear, match="make hearing"):
            await Whisper(tmp_path).write_down(bytes(4))


class TestSetup:
    def test_a_model_is_kept_only_when_its_checksum_matches(self, tmp_path: Path) -> None:
        good = b"the model"
        served = {"/good": good, "/bad": b"the medol"}
        transport = httpx.MockTransport(
            lambda request: httpx.Response(200, content=served[request.url.path])
        )

        def model(path: str) -> setup.SpeechModel:
            sha256 = hashlib.sha256(good).hexdigest()
            url = f"https://models.example{path}"
            return setup.SpeechModel(f"{path[1:]}.bin", "A model", url, len(good), sha256)

        said: list[str] = []
        setup.download(model("/good"), tmp_path, said.append, transport)
        assert (tmp_path / "good.bin").read_bytes() == good
        served.clear()
        setup.download(model("/good"), tmp_path, said.append, transport)
        assert said[-1] == "A model: here already."

        served["/bad"] = b"the medol"
        with pytest.raises(SystemExit, match="checksum"):
            setup.download(model("/bad"), tmp_path, said.append, transport)
        assert [p.name for p in tmp_path.iterdir()] == ["good.bin"]

    def test_every_model_is_pinned_to_a_revision(self) -> None:
        for model in setup.MODELS:
            assert len(model.sha256) == 64
            assert len(model.url.split("/resolve/")[1].split("/")[0]) == 40
