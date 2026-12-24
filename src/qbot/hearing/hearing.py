"""What the rest of qbot sees of hearing: `Hearing.hear` turns one recording into its words, or
raises `CantHear` with why not, in the Owner's words.

Two steps, apart on purpose (ADR-0001 amendment qbot#96): a locked-down container opens the file
(`qbot.hearing.container`), since audio decoders are where a crafted file would strike; then a
process on the Mac, which only ever sees plain samples, writes down the words
(`qbot.hearing.whisper`). Neither the audio nor its samples are kept.

Only a recording the Owner made is heard as their words: the caller tells which those are. Anyone
else's voice, in a file sent on, never comes here.
"""

import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Literal, Protocol

MAX_SECONDS = 5 * 60
RATE = 16_000
# The most samples a recording has, as 16-bit bytes.
MAX_SOUND = MAX_SECONDS * RATE * 2
MAX_FILE = 25 * 1024 * 1024
MAX_WORDS = 20_000

type Language = Literal["he", "en"]

NOTHING_HEARD = "I couldn't hear any words in that recording. Try again, or send it as text."
TOO_LONG = "That recording is over 5 minutes, more than I can listen to. Send a shorter one."
TOO_LARGE = "That recording is over 25 MB, more than I can listen to. Send a shorter one."
UNREADABLE = "I couldn't open that recording. Try again, or send it as text."
FAILED = "Something went wrong as I listened to that recording. Try again, or send it as text."
NOT_SET_UP = (
    "I can't listen to recordings yet. On the Mac, run `make hearing` in qbot's folder once "
    "(it downloads about 3.7 GB)."
)

_NOT_WORDS = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f\u200b-\u200f\u202a-\u202e\u2066-\u2069]")


class CantHear(Exception):
    """Why a recording couldn't be turned into words, in the Owner's words."""


@dataclass(frozen=True)
class Heard:
    text: str
    language: Language


class Ears(Protocol):
    """What the app hears with: `Hearing`, or a fake in tests."""

    async def hear(self, recording: bytes) -> Heard: ...

    async def aclose(self) -> None: ...


class Transcriber(Protocol):
    async def write_down(self, sound: bytes) -> Heard: ...

    async def aclose(self) -> None: ...


class Hearing:
    def __init__(
        self, *, unpack: Callable[[bytes], Awaitable[bytes]], transcriber: Transcriber
    ) -> None:
        self._unpack = unpack
        self._transcriber = transcriber

    async def hear(self, recording: bytes) -> Heard:
        if len(recording) > MAX_FILE:
            raise CantHear(TOO_LARGE)
        heard = await self._transcriber.write_down(await self._unpack(recording))
        text = _NOT_WORDS.sub("", heard.text).strip()[:MAX_WORDS]
        if not text:
            raise CantHear(NOTHING_HEARD)
        return Heard(text=text, language=heard.language)

    async def aclose(self) -> None:
        await self._transcriber.aclose()
