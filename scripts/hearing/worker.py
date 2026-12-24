"""The transcriber's process on the Mac (qbot#96): recordings in, their words out. It runs in an
environment of its own (`make hearing`), started and stopped by `qbot.hearing.whisper`.

In: each recording as four bytes of length (big-endian), then that many bytes of samples (16 kHz,
one channel, signed 16-bit). Out: one JSON line each, `{"language": "he", "text": "…"}`; empty
text means there was nothing to hear.

A small model picks Hebrew or English first, since no one model writes both down well: ivrit.ai's,
tuned for Hebrew, writes English in Hebrew letters. Only the last language's large model is kept in
memory."""

import json
import os
import struct
import sys
from pathlib import Path

import numpy as np
from pywhispercpp.model import Model

# The quietest recording worth transcribing: Whisper makes words up out of silence.
QUIET = 0.002


def main() -> None:
    # Whatever the libraries print goes to stderr, so stdout holds answers alone.
    answers = os.fdopen(os.dup(1), "w", encoding="utf-8")
    os.dup2(2, 1)
    folder = Path(sys.argv[1])
    files = {"he": "hebrew.bin", "en": "english.bin"}

    def load(name: str) -> Model:
        return Model(str(folder / name), print_progress=False, print_realtime=False)

    chooser = load("chooser.bin")
    loaded: tuple[str, Model] | None = None
    stdin = sys.stdin.buffer
    while len(header := stdin.read(4)) == 4:
        (size,) = struct.unpack(">I", header)
        samples = np.frombuffer(stdin.read(size), dtype="<i2").astype(np.float32) / 32768
        if samples.size == 0 or float(np.sqrt(np.mean(samples**2))) < QUIET:
            answer = {"language": "en", "text": ""}
        else:
            _, chances = chooser.auto_detect_language(samples)
            language = "he" if chances["he"] >= chances["en"] else "en"
            if loaded is None or loaded[0] != language:
                loaded = None  # Freed before the next one loads.
                loaded = (language, load(files[language]))
            segments = loaded[1].transcribe(samples, language=language)
            text = " ".join(segment.text.strip() for segment in segments).strip()
            answer = {"language": language, "text": text}
        answers.write(json.dumps(answer, ensure_ascii=False) + "\n")
        answers.flush()


if __name__ == "__main__":
    main()
