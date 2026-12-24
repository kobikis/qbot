"""The container that opens a recording (`qbot-hearing`, built by `make hearing-image` from
docker/hearing.Dockerfile): the file on its stdin, plain samples on its stdout, one container per
recording. Locked down as the agent's is (ADR-0001), and with no network at all: no env, no mount,
no port, a read-only root, nothing writable.

What it answers may be a crafted file's doing, so it is only ever taken as samples: an even
number of bytes, at most five minutes of them. Its exit code picks the app's own words."""

import asyncio
import contextlib
import json
import logging
import uuid
from collections.abc import Awaitable, Callable, Sequence

from qbot.container.code_hash import files_hash, image_files
from qbot.container.docker import DockerError, docker_cli_env, real_docker
from qbot.hearing.hearing import FAILED, MAX_SECONDS, MAX_SOUND, TOO_LONG, UNREADABLE, CantHear

log = logging.getLogger("qbot.hearing")

HEARING_IMAGE = "qbot-hearing"
HEARING_CODE_LABEL = "qbot.hearing-code"
REBUILD = "make hearing-image"
UNPACK_SECONDS = 60.0

DOCKER_DOWN = "Docker isn't running, so I can't open recordings. Start Docker Desktop."
IMAGE_MISSING = f"I can't open recordings yet. On the Mac, run `{REBUILD}` in qbot's folder."
STALE_IMAGE = (
    f"What opens recordings is older than qbot's code. On the Mac, run `{REBUILD}` in qbot's "
    "folder."
)

# docker/hearing/unpack.py's exit codes.
_WORDS = {3: UNREADABLE, 4: TOO_LONG}


def hearing_code_hash() -> str:
    """The hash `make hearing-image` labels the image with, and the app checks it against."""
    return files_hash(
        image_files(files=("docker/hearing.Dockerfile",), folders=("docker/hearing",))
    )


def unpack_run_args(name: str) -> list[str]:
    return [
        "run",
        "-i",
        "--rm",
        "--name",
        name,
        "--user",
        "10003:10003",
        "--read-only",
        "--cap-drop",
        "ALL",
        "--security-opt",
        "no-new-privileges",
        "--init",
        "--memory",
        "512m",
        "--cpus",
        "1",
        "--pids-limit",
        "64",
        "--network",
        "none",
        HEARING_IMAGE,
        "python",
        "/app/unpack.py",
        str(MAX_SECONDS),
    ]


async def run_docker(args: Sequence[str], data: bytes, limit: int) -> tuple[int, bytes]:
    """`docker <args>` given `data`: its exit code and at most `limit` + 1 bytes of its stdout."""
    process = await asyncio.create_subprocess_exec(
        "docker",
        *args,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
        env=docker_cli_env(),
    )
    stdin, stdout = process.stdin, process.stdout
    assert stdin is not None  # noqa: S101 (both are pipes)
    assert stdout is not None  # noqa: S101

    async def send() -> None:
        with contextlib.suppress(ConnectionError):
            stdin.write(data)
            await stdin.drain()
        stdin.close()

    async def receive() -> bytes:
        got = bytearray()
        while len(got) <= limit and (chunk := await stdout.read(65_536)):
            got += chunk
        return bytes(got[: limit + 1])

    try:
        _, out = await asyncio.gather(send(), receive())
        if len(out) > limit:
            return 4, out
        return await process.wait(), out
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()


class Unpacker:
    def __init__(
        self,
        *,
        docker: Callable[[Sequence[str]], Awaitable[str]] = real_docker,
        run: Callable[[Sequence[str], bytes, int], Awaitable[tuple[int, bytes]]] = run_docker,
        code_hash: Callable[[], str] = hearing_code_hash,
    ) -> None:
        self._docker = docker
        self._run = run
        self._code_hash = code_hash

    async def _ready(self) -> None:
        try:
            await self._docker(["version", "--format", "{{.Server.Version}}"])
        except DockerError:
            raise CantHear(DOCKER_DOWN) from None
        try:
            labels = json.loads(
                await self._docker(
                    ["image", "inspect", "--format", "{{json .Config.Labels}}", HEARING_IMAGE]
                )
            )
        except DockerError, ValueError:
            raise CantHear(IMAGE_MISSING) from None
        if not isinstance(labels, dict) or labels.get(HEARING_CODE_LABEL) != self._code_hash():  # pyright: ignore[reportUnknownMemberType]
            raise CantHear(STALE_IMAGE)

    async def __call__(self, recording: bytes) -> bytes:
        await self._ready()
        name = f"qbot-hearing-{uuid.uuid4().hex[:12]}"
        try:
            async with asyncio.timeout(UNPACK_SECONDS):
                code, sound = await self._run(unpack_run_args(name), recording, MAX_SOUND)
        except TimeoutError:
            code, sound = -1, b""
            log.warning("A recording took over %s seconds to open; it was stopped", UNPACK_SECONDS)
        except OSError:
            raise CantHear(DOCKER_DOWN) from None
        if code != 0:
            # `docker run` stopped early may leave its container behind.
            with contextlib.suppress(DockerError):
                await self._docker(["rm", "-f", name])
            log.warning("A recording couldn't be opened (exit %s)", code)
            raise CantHear(_WORDS.get(code, FAILED))
        if not sound or len(sound) % 2:
            raise CantHear(UNREADABLE)
        return sound


if __name__ == "__main__":
    print(hearing_code_hash())
