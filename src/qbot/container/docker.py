"""A Task in the agent's container, through the Docker CLI (Docker Desktop on the Owner's Mac).

Before each Task it checks Docker is running, the image is there and holds today's agent code
(its label against `agent_code_hash()`), makes the internal network and the relay to the
gateway, then runs `docker run -i` with the Task's request on stdin and reads its stdout. The
container is usually started already (`qbot.container.spare`), waiting for that request.
"""

import asyncio
import contextlib
import json
import logging
import os
from collections import deque
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from typing import Protocol

from qbot.agent.protocol import TaskRequest
from qbot.container.code_hash import CODE_LABEL, agent_code_hash
from qbot.container.spare import Spare, SpareContainers
from qbot.container.spec import (
    AGENT_IMAGE,
    ContainerNames,
    agent_container_spec,
    container_names,
    docker_run_args,
    relay_connect_args,
    relay_run_args,
)
from qbot.tasks.events import MAX_LINE_BYTES
from qbot.tasks.runner import AgentUnavailable

log = logging.getLogger("qbot.container")

# While one of these holds, Tasks wait in the queue and the UI's banner says it (qbot#6).
DOCKER_NOT_RUNNING = "Docker isn't running, so qbot's agent can't start. Start Docker Desktop."
REBUILD = "make agent-image"


def image_missing(image: str) -> str:
    return f"qbot's agent image {image} is missing. Build it with `{REBUILD}`."


STALE_IMAGE = f"qbot's agent image is older than qbot's code. Rebuild it with `{REBUILD}`."


def network_not_internal(network: str) -> str:
    return (
        f"The Docker network {network} isn't internal, so qbot's agent could reach anywhere on "
        f"it. Remove it (docker network rm {network}) and qbot makes it again."
    )


class DockerError(Exception):
    """A Docker CLI call failed. Its message is Docker's, on one line and short."""


DockerCli = Callable[[Sequence[str]], Awaitable[str]]

# What the Docker CLI's own process gets of the app's env: where Docker is, nothing secret.
_DOCKER_ENV = (
    "PATH",
    "HOME",
    "LANG",
    "TZ",
    "DOCKER_HOST",
    "DOCKER_CONTEXT",
    "DOCKER_CONFIG",
    "DOCKER_CERT_PATH",
    "DOCKER_TLS_VERIFY",
)


def docker_cli_env() -> dict[str, str]:
    return {name: os.environ[name] for name in _DOCKER_ENV if name in os.environ}


async def real_docker(args: Sequence[str]) -> str:
    process = await asyncio.create_subprocess_exec(
        "docker",
        *args,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        env=docker_cli_env(),
    )
    try:
        out, err = await asyncio.wait_for(process.communicate(), timeout=60)
    except TimeoutError:
        process.kill()
        raise DockerError("Docker didn't answer in 60 seconds.") from None
    if process.returncode != 0:
        raise DockerError(" ".join(err.decode(errors="replace").split())[:200] or "failed")
    return out.decode(errors="replace")


class AgentProcess(Protocol):
    """The `docker run -i` process: what the runner uses of `asyncio.subprocess.Process`."""

    @property
    def returncode(self) -> int | None: ...

    async def send(self, data: bytes) -> None:
        """Writes `data` to its stdin, then closes it."""
        ...

    def stdout_lines(self) -> AsyncIterator[bytes]: ...

    async def wait(self) -> int: ...

    def kill(self) -> None: ...


class _Subprocess:
    def __init__(self, process: asyncio.subprocess.Process) -> None:
        self._process = process
        self._stderr: deque[str] = deque(maxlen=20)
        self._stderr_job = asyncio.create_task(self._read_stderr())

    @property
    def returncode(self) -> int | None:
        return self._process.returncode

    async def _read_stderr(self) -> None:
        if self._process.stderr is None:
            return
        async for line in self._process.stderr:
            self._stderr.append(line.decode(errors="replace").rstrip()[:500])

    async def send(self, data: bytes) -> None:
        stdin = self._process.stdin
        if stdin is None:
            raise DockerError("The agent's container has no stdin.")
        stdin.write(data)
        await stdin.drain()
        stdin.close()

    async def stdout_lines(self) -> AsyncIterator[bytes]:
        stdout = self._process.stdout
        if stdout is None:
            return
        try:
            while line := await stdout.readline():
                yield line
        except ValueError:
            # Its stdout ends here while it still runs: the run stops it and removes its container.
            raise DockerError(
                f"The agent wrote a line over {MAX_LINE_BYTES} bytes; it is stopped."
            ) from None

    async def wait(self) -> int:
        code = await self._process.wait()
        await self._stderr_job
        if code != 0:
            log.warning("The agent's container exited %s: %s", code, " | ".join(self._stderr))
        return code

    def kill(self) -> None:
        if self._process.returncode is None:
            self._process.kill()


async def spawn_docker(args: Sequence[str], *, program: str = "docker") -> AgentProcess:
    """`docker <args>`, its stdio piped (`program` stands in for docker in tests)."""
    process = await asyncio.create_subprocess_exec(
        program,
        *args,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        env=docker_cli_env(),
        limit=MAX_LINE_BYTES + 1,
    )
    return _Subprocess(process)


class DockerAgentRunner:
    def __init__(
        self,
        *,
        gateway_port: int,
        docker: DockerCli = real_docker,
        spawn: Callable[[Sequence[str]], Awaitable[AgentProcess]] = spawn_docker,
        names: ContainerNames | None = None,
        image: str = AGENT_IMAGE,
        code_hash: Callable[[], str] = agent_code_hash,
        keep_spare: bool = False,
    ) -> None:
        self.gateway_port = gateway_port
        self.names = names or container_names()
        self.image = image
        self._docker = docker
        self._spawn = spawn
        self._code_hash = code_hash
        self._relay_started = False
        self._preparing = asyncio.Lock()
        self._spares = (
            SpareContainers(make=self._make_spare, docker=docker, code_hash=code_hash)
            if keep_spare
            else None
        )

    def start(self) -> None:
        """As the app starts serving: from now on a container waits for the next Task."""
        if self._spares is not None:
            self._spares.start()

    async def aclose(self) -> None:
        if self._spares is not None:
            await self._spares.aclose()

    async def _make_spare(self, spare_id: str) -> Spare:
        await self.prepare()
        code = self._code_hash()
        spec = agent_container_spec(spare_id, self.names, self.image)
        return Spare(spec.name, await self._spawn(docker_run_args(spec)), code)

    async def prepare(self) -> None:
        """Docker running, today's image, the internal network and the relay; or
        `AgentUnavailable` saying what to do. One at a time: two would both make the relay."""
        async with self._preparing:
            await self._prepare()

    async def _prepare(self) -> None:
        docker = self._docker
        try:
            await docker(["version", "--format", "{{.Server.Version}}"])
        except DockerError:
            raise AgentUnavailable(DOCKER_NOT_RUNNING) from None
        try:
            labels = await docker(
                ["image", "inspect", "--format", "{{json .Config.Labels}}", self.image]
            )
        except DockerError:
            raise AgentUnavailable(image_missing(self.image)) from None
        try:
            parsed: object = json.loads(labels)
        except ValueError:
            parsed = None
        label = parsed.get(CODE_LABEL) if isinstance(parsed, dict) else None  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
        if label != self._code_hash():
            raise AgentUnavailable(STALE_IMAGE)
        try:
            await self._ensure_network(self.names.network, internal=True)
            await self._ensure_network(self.names.egress_network, internal=False)
            await self._ensure_relay()
        except DockerError as error:
            raise AgentUnavailable(
                f"Docker couldn't make qbot's agent network or its relay to the gateway ({error})."
            ) from None

    async def _ensure_network(self, name: str, *, internal: bool) -> None:
        try:
            state = (
                await self._docker(["network", "inspect", "--format", "{{.Internal}}", name])
            ).strip()
        except DockerError:
            await self._docker(["network", "create", *(["--internal"] if internal else []), name])
            return
        if internal and state != "true":
            raise AgentUnavailable(network_not_internal(name))

    async def _ensure_relay(self) -> None:
        relay = self.names.relay
        if self._relay_started:
            try:
                running = await self._docker(["inspect", "--format", "{{.State.Running}}", relay])
                if running.strip() == "true":
                    return
            except DockerError:
                pass
        # Started afresh by each run of the app, since the gateway's port may have changed.
        with contextlib.suppress(DockerError):
            await self._docker(["rm", "-f", relay])
        await self._docker(relay_run_args(self.gateway_port, self.names, self.image))
        await self._docker(relay_connect_args(self.names))
        self._relay_started = True

    async def run(self, request: TaskRequest) -> AsyncIterator[str]:
        await self.prepare()
        # The key crosses here, on stdin, and nowhere else.
        name, process = await self._handed(request, request.model_dump_json().encode() + b"\n")
        try:
            async for line in process.stdout_lines():
                if self._spares is not None:
                    # Under way: the next container's start no longer slows this Task's.
                    self._spares.refill()
                yield line.decode(errors="replace")
            await process.wait()
        finally:
            await self._stop(name, process)
            if self._spares is not None:
                self._spares.refill()

    async def _handed(self, request: TaskRequest, line: bytes) -> tuple[str, AgentProcess]:
        """The container that has the request: the spare, or one started for it now."""
        spare = await self._spares.take() if self._spares is not None else None
        if spare is not None:
            try:
                await spare.process.send(line)
                log.info("Task %s runs in %s", request.task_id, spare.name)
                return spare.name, spare.process
            except OSError:
                # It died as it was taken: nothing ran.
                await self._stop(spare.name, spare.process)
            except BaseException:
                await self._stop(spare.name, spare.process)
                raise
        spec = agent_container_spec(request.task_id, self.names, self.image)
        process = await self._spawn(docker_run_args(spec))
        try:
            await process.send(line)
        except BaseException:
            await self._stop(spec.name, process)
            raise
        return spec.name, process

    async def _stop(self, name: str, process: AgentProcess) -> None:
        if process.returncode is None:
            process.kill()
            with contextlib.suppress(DockerError):
                await self._docker(["rm", "-f", name])
