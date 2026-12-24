"""Opt-in: qbot really hears (qbot#96), through the built image and the Mac's own transcriber.
Run it after `make hearing`, on a Mac with the Carmit (Hebrew) and Samantha (English) voices:

    make hearing-smoke

The Mac speaks a sentence in each language; no one's recording is used."""

import os
import subprocess
from pathlib import Path

import pytest

from qbot.hearing import setup
from qbot.hearing.container import Unpacker
from qbot.hearing.hearing import CantHear, Hearing
from qbot.hearing.whisper import Whisper

pytestmark = [
    pytest.mark.anyio,
    pytest.mark.skipif(
        os.environ.get("QBOT_HEARING_TEST") != "1",
        reason="needs Docker, a Mac and `make hearing`: make hearing-smoke",
    ),
]


def spoken(folder: Path, voice: str, words: str) -> bytes:
    said, clip = folder / "said.aiff", folder / "clip.m4a"
    subprocess.run(["/usr/bin/say", "-v", voice, "-o", said, words], check=True)  # noqa: S603
    subprocess.run(["/usr/bin/afconvert", "-f", "m4af", "-d", "aac", said, clip], check=True)  # noqa: S603
    return clip.read_bytes()


async def test_each_language_is_written_down_in_its_own_letters(tmp_path: Path) -> None:
    hearing = Hearing(unpack=Unpacker(), transcriber=Whisper(setup.default_home()))
    try:
        hebrew = await hearing.hear(spoken(tmp_path, "Carmit", "תזכיר לי מחר להתקשר לרופא השיניים"))
        english = await hearing.hear(spoken(tmp_path, "Samantha", "Remind me to call the dentist."))
        with pytest.raises(CantHear):
            await hearing.hear(b"not audio at all")
    finally:
        await hearing.aclose()
    assert hebrew.language == "he"
    assert "לרופא השיניים" in hebrew.text
    assert english.language == "en"
    assert "call the dentist" in english.text.lower()
