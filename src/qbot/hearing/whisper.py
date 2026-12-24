"""The transcriber: a process of its own on the Mac's graphics chip (`scripts/hearing/worker.py`),
started for the first recording and stopped once none has come for a while, since its models take
gigabytes of memory. One recording at a time. It gets samples on stdin and nothing of the app's:
no env but where programs are, no secret, no argument but the models' folder.
"""

import asyncio
import contextlib
import logging
import os
import struct
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from qbot.hearing import setup
from qbot.hearing.hearing import FAILED, NOT_SET_UP, CantHear, Heard, Language

log = logging.getLogger("qbot.hearing")

IDLE_SECONDS = 120.0
# The first recording also waits for the models to load.
ANSWER_SECONDS = 180.0
MAX_LINE = 1024 * 1024


class _Answer(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    language: Language
    text: Annotated[str, Field(max_length=200_000)]


async def _spawn(home: Path) -> asyncio.subprocess.Process:
    return await asyncio.create_subprocess_exec(
        str(setup.python(home)),
        "-I",
        str(setup.WORKER),
        str(setup.models(home)),
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
        env={name: os.environ[name] for name in ("PATH", "HOME", "TMPDIR") if name in os.environ},
        limit=MAX_LINE,
    )


class Whisper:
    def __init__(
        self,
        home: Path,
        *,
        spawn: Callable[[Path], Awaitable[asyncio.subprocess.Process]] = _spawn,
        ready: Callable[[Path], bool] = setup.is_ready,
        idle_seconds: float = IDLE_SECONDS,
        answer_seconds: float = ANSWER_SECONDS,
    ) -> None:
        self._home = home
        self._spawn = spawn
        self._ready = ready
        self._idle_seconds = idle_seconds
        self._answer_seconds = answer_seconds
        self._process: asyncio.subprocess.Process | None = None
        self._one_at_a_time = asyncio.Lock()
        self._idle: asyncio.Task[None] | None = None

    async def write_down(self, sound: bytes) -> Heard:
        async with self._one_at_a_time:
            if self._idle is not None:
                self._idle.cancel()
                self._idle = None
            if not await asyncio.to_thread(self._ready, self._home):
                raise CantHear(NOT_SET_UP)
            try:
                async with asyncio.timeout(self._answer_seconds):
                    line = await self._ask(sound)
                answer = _Answer.model_validate_json(line)
            except (TimeoutError, OSError, ValueError, ValidationError) as error:
                log.warning("The transcriber failed (%s); it is stopped", type(error).__name__)
                await self._stop()
                raise CantHear(FAILED) from None
            except asyncio.CancelledError:
                # Half an answer may be on its way: the next recording gets a fresh process.
                await self._stop()
                raise
            self._idle = asyncio.create_task(self._stop_when_idle())
            return Heard(text=answer.text, language=answer.language)

    async def _ask(self, sound: bytes) -> bytes:
        if self._process is None or self._process.returncode is not None:
            self._process = await self._spawn(self._home)
        stdin, stdout = self._process.stdin, self._process.stdout
        if stdin is None or stdout is None:
            raise OSError("no pipes")
        stdin.write(struct.pack(">I", len(sound)) + sound)
        await stdin.drain()
        return await stdout.readline()

    async def _stop_when_idle(self) -> None:
        await asyncio.sleep(self._idle_seconds)
        async with self._one_at_a_time:
            self._idle = None
            await self._stop()

    async def _stop(self) -> None:
        process, self._process = self._process, None
        if process is not None and process.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                process.kill()
            await process.wait()

    async def aclose(self) -> None:
        if self._idle is not None:
            self._idle.cancel()
            self._idle = None
        await self._stop()
