"""The Browser's container (ADR-0007), field by field, and the driver that runs one per Task.

**The container** (`qbot-browser`, built by `make browser-image` from docker/browser.Dockerfile):
Playwright's Chromium and a small driver (`docker/browser/driver.py`) that reads one JSON request
a line on stdin and answers one a line on stdout. Locked down as the agent's is (ADR-0001): a
non-root user, a read-only root, every capability dropped, no new privileges, `--init`, memory,
CPU and process limits, a tmpfs `/tmp` (the browser's profile, gone with the container) as its
only writable place. **No env, no mounts, no published port**: its stdin and stdout are the app's
only way in, so nothing but the app can drive it.

**Its network** is `qbot-browser`, made `--internal`: no route out at all. Its one exit is the
relay `qbot-browser-relay` (the agent's relay, in the agent's image), on it as
`qbot-browser-proxy` and on its own egress network, passing TCP to the app's filtering proxy on
the Mac's loopback (`qbot.browser.proxy`), which allows `CONNECT` to public addresses on 443 only.
The browser is told to send every connection there, loopback ones too.

**One container per Task**, started on its first `open_page`, killed and removed when the Task's
browser is discarded: no cookies, cache or storage reach another Task.

What the container answers is a hostile page's, through a browser that may have been exploited:
each line is capped and parsed strictly, and its own words never reach the model (a failure is
worded here). A line that doesn't parse, or a container that stops, loses the page (`PageLost`).
"""

import asyncio
import contextlib
import json
import logging
import re
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from typing import Annotated, Any, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from qbot.agent.protocol import GATEWAY_CONTAINER_PORT
from qbot.browser.driver import Blocked, Node, Page, PageFailed, PageLost, PageTimedOut
from qbot.browser.proxy import DEFAULT_PROXY_PORT, BrowserProxy
from qbot.container.code_hash import files_hash, image_files
from qbot.container.docker import DockerError, docker_cli_env, real_docker
from qbot.container.spec import AGENT_IMAGE, AGENT_USER

log = logging.getLogger("qbot.browser")

BROWSER_IMAGE = "qbot-browser"
BROWSER_CODE_LABEL = "qbot.browser-code"
# The image's own non-root user (docker/browser.Dockerfile).
BROWSER_USER = "10002:10002"
PROXY_HOST = "qbot-browser-proxy"
PROXY_URL = f"http://{PROXY_HOST}:{GATEWAY_CONTAINER_PORT}"
BROWSER_COMMAND = ("python", "/app/driver.py", PROXY_URL)
# What docker/browser.Dockerfile copies in.
BROWSER_IMAGE_FILES = ("docker/browser.Dockerfile",)
BROWSER_IMAGE_FOLDERS = ("docker/browser",)
# The longest line the container may write: a page's nodes, capped by its driver well below.
MAX_REPLY_BYTES = 4 * 1024 * 1024
REBUILD = "make browser-image"

BROWSER_DOCKER_DOWN = "Docker isn't running, so the Browser can't start. Start Docker Desktop."
STALE_BROWSER_IMAGE = f"The Browser's image is older than qbot's code. Rebuild it with `{REBUILD}`."
UNREACHABLE = (
    "That page couldn't be reached: the Browser reaches public https:// sites only, and this "
    "one refused, isn't there, or isn't public."
)
FAILED = "The Browser couldn't do that on this page."


def browser_image_missing(image: str) -> str:
    return f"The Browser's image {image} is missing. Build it with `{REBUILD}`."


def browser_code_hash() -> str:
    """The hash `make browser-image` labels the image with, and the app checks it against."""
    return files_hash(image_files(files=BROWSER_IMAGE_FILES, folders=BROWSER_IMAGE_FOLDERS))


@dataclass(frozen=True)
class BrowserNames:
    container_prefix: str = "qbot-browser-task"
    network: str = "qbot-browser"
    egress_network: str = "qbot-browser-egress"
    relay: str = "qbot-browser-relay"


def browser_names(suffix: str = "") -> BrowserNames:
    """Today's names, with `suffix` on each (the opt-in test's, so it never touches the app's)."""
    if suffix == "":
        return BrowserNames()
    if not re.fullmatch(r"-[a-z0-9][a-z0-9_.-]*", suffix):
        raise ValueError("A name suffix is a dash, then lowercase letters, digits, _, . or -.")
    names = BrowserNames()
    return BrowserNames(
        container_prefix=names.container_prefix + suffix,
        network=names.network + suffix,
        egress_network=names.egress_network + suffix,
        relay=names.relay + suffix,
    )


@dataclass(frozen=True)
class BrowserContainerSpec:
    name: str
    image: str
    network: str
    command: tuple[str, ...] = BROWSER_COMMAND
    user: str = BROWSER_USER
    env: dict[str, str] = field(default_factory=dict[str, str])
    mounts: tuple[str, ...] = ()
    published_ports: tuple[str, ...] = ()
    read_only: bool = True
    cap_drop: tuple[str, ...] = ("ALL",)
    security_opt: tuple[str, ...] = ("no-new-privileges",)
    init: bool = True
    memory: str = "2g"
    cpus: str = "1"
    pids_limit: int = 512
    shm_size: str = "256m"
    tmpfs: tuple[tuple[str, str], ...] = (("/tmp", "rw,noexec,nosuid,nodev,size=512m"),)  # noqa: S108


def browser_container_spec(
    task_id: str, names: BrowserNames, image: str = BROWSER_IMAGE
) -> BrowserContainerSpec:
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,63}", task_id):
        raise ValueError("A Task id is lowercase letters, digits and dashes.")
    return BrowserContainerSpec(
        name=f"{names.container_prefix}-{task_id[:24]}", image=image, network=names.network
    )


def browser_run_args(spec: BrowserContainerSpec) -> list[str]:
    """`docker run -i` for `spec`: everything it says and nothing more. There is no `--env`,
    `--mount`, `--volume` or `--publish` to give, because the spec has none."""
    if spec.env or spec.mounts or spec.published_ports or not spec.read_only:
        raise ValueError("The Browser's container gets no env, no mounts and no ports.")
    return [
        "run",
        "-i",
        "--rm",
        "--name",
        spec.name,
        "--user",
        spec.user,
        "--read-only",
        *[arg for cap in spec.cap_drop for arg in ("--cap-drop", cap)],
        *[arg for opt in spec.security_opt for arg in ("--security-opt", opt)],
        *(["--init"] if spec.init else []),
        "--memory",
        spec.memory,
        "--cpus",
        spec.cpus,
        "--pids-limit",
        str(spec.pids_limit),
        "--shm-size",
        spec.shm_size,
        *[arg for path, opts in spec.tmpfs for arg in ("--tmpfs", f"{path}:{opts}")],
        "--network",
        spec.network,
        spec.image,
        *spec.command,
    ]


def relay_run_args(proxy_port: int, names: BrowserNames, image: str = AGENT_IMAGE) -> list[str]:
    """The relay to the proxy, on the egress network: the agent's relay (`qbot.agent.relay`), in
    the agent's image, passing TCP from :8080 to host.docker.internal:`proxy_port` only."""
    return [
        "run",
        "--detach",
        "--name",
        names.relay,
        "--network",
        names.egress_network,
        "--add-host",
        "host.docker.internal:host-gateway",
        "--user",
        AGENT_USER,
        "--read-only",
        "--cap-drop",
        "ALL",
        "--security-opt",
        "no-new-privileges",
        "--init",
        "--memory",
        "128m",
        "--cpus",
        "0.5",
        "--pids-limit",
        "64",
        image,
        "python",
        "-m",
        "qbot.agent.relay",
        str(proxy_port),
    ]


RELAY_TRIES = 50
RELAY_WAIT = 0.2
_RELAY_PROBE = (
    "import socket; "
    f"socket.create_connection(('127.0.0.1', {GATEWAY_CONTAINER_PORT}), timeout=1).close()"
)


def relay_probe_args(names: BrowserNames) -> list[str]:
    """Inside the relay: whether it listens yet."""
    return ["exec", names.relay, "python", "-c", _RELAY_PROBE]


def relay_connect_args(names: BrowserNames) -> list[str]:
    """Puts the relay on the Browser's network, where the browser reaches it as its proxy."""
    return ["network", "connect", "--alias", PROXY_HOST, names.network, names.relay]


# --- What the container answers, parsed strictly ---


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)


class _Node(_Strict):
    role: Annotated[str, Field(max_length=40)]
    name: Annotated[str, Field(max_length=2000)] = ""
    depth: Annotated[int, Field(ge=0, le=100)] = 0
    n: Annotated[int, Field(ge=1, le=100_000)] | None = None
    href: Annotated[str, Field(max_length=4000)] | None = None
    value: Annotated[str, Field(max_length=4000)] | None = None
    options: Annotated[list[Annotated[str, Field(max_length=500)]], Field(max_length=500)] = []
    kind: Annotated[str, Field(pattern=r"^[a-z-]{1,20}$")] | None = None


class _Page(_Strict):
    url: Annotated[str, Field(max_length=4000)]
    title: Annotated[str, Field(max_length=2000)] = ""
    nodes: Annotated[list[_Node], Field(max_length=5000)]


type _Error = Literal[
    "timeout",
    "unreachable",
    "failed",
    "no_element",
    "refused",
    "download",
    "bad_value",
    "no_option",
    "not_actionable",
]


class _Reply(_Strict):
    ok: bool
    page: _Page | None = None
    blocked: Annotated[
        list[Literal["download", "form", "popup", "upload"]], Field(max_length=4)
    ] = []
    # What went wrong, as one of these words; the container's own words are never kept.
    error: _Error | None = None


NO_ELEMENT = "That element isn't on the page any more: read_page again for the page as it is now."
ACT_REFUSED = (
    "The Browser won't do that: it opens public https:// pages only and never uploads a file."
)
DOWNLOAD = "That is a file to download: the Browser never downloads. Give the Owner the link."
BAD_VALUE = "The field didn't take that text: a date field takes 2027-01-10, a number field digits."
NO_OPTION = "The select has no such option: pick one of its options as the snapshot words it."
NOT_ACTIONABLE = (
    "The element couldn't be reached: something on the page covers it (a cookie banner, a "
    "dialog) or it is disabled. read_page to see the page as it is now."
)
_WORDS: dict[str, str] = {
    "unreachable": UNREACHABLE,
    "no_element": NO_ELEMENT,
    "download": DOWNLOAD,
    "bad_value": BAD_VALUE,
    "no_option": NO_OPTION,
    "not_actionable": NOT_ACTIONABLE,
}


def page_of(reply: _Page, blocked: tuple[Blocked, ...] = ()) -> Page:
    return Page(
        url=reply.url,
        title=reply.title,
        nodes=tuple(
            Node(
                role=n.role,
                name=n.name,
                depth=n.depth,
                n=n.n,
                href=n.href,
                value=n.value,
                options=tuple(n.options),
                kind=n.kind,
            )
            for n in reply.nodes
        ),
        blocked=blocked,
    )


class BrowserProcess(Protocol):
    """`docker run -i` for one Task's browser, kept open: a line in, a line out."""

    @property
    def returncode(self) -> int | None: ...

    async def write_line(self, data: bytes) -> None: ...

    async def read_line(self) -> bytes:
        """The next line; empty once the container has stopped."""
        ...

    def kill(self) -> None: ...

    async def wait(self) -> int: ...


class _Subprocess:
    def __init__(self, process: asyncio.subprocess.Process) -> None:
        self._process = process

    @property
    def returncode(self) -> int | None:
        return self._process.returncode

    async def write_line(self, data: bytes) -> None:
        stdin = self._process.stdin
        if stdin is None:
            raise PageLost
        stdin.write(data + b"\n")
        await stdin.drain()

    async def read_line(self) -> bytes:
        stdout = self._process.stdout
        if stdout is None:
            return b""
        try:
            return await stdout.readline()
        except ValueError:
            return b""  # Over its limit: the session takes the page as lost.

    def kill(self) -> None:
        if self._process.returncode is None:
            self._process.kill()

    async def wait(self) -> int:
        return await self._process.wait()


async def spawn_browser(args: Sequence[str]) -> BrowserProcess:
    process = await asyncio.create_subprocess_exec(
        "docker",
        *args,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
        env=docker_cli_env(),
        limit=MAX_REPLY_BYTES,
    )
    return _Subprocess(process)


def _ms(seconds: float) -> int:
    return int(seconds * 1000)


class ContainerSession:
    """One Task's browser in its container: one request at a time."""

    def __init__(
        self,
        process: BrowserProcess,
        name: str,
        docker: Callable[[Sequence[str]], Awaitable[str]],
        forget: Callable[[ContainerSession], None] = lambda _: None,
    ) -> None:
        self._process = process
        self._name = name
        self._docker = docker
        self._forget = forget
        self._lock = asyncio.Lock()

    async def call(self, request: dict[str, Any]) -> Page:
        async with self._lock:
            if self._process.returncode is not None:
                raise PageLost
            try:
                await self._process.write_line(json.dumps(request).encode())
                line = await self._process.read_line()
            except ConnectionError, OSError:
                raise PageLost from None
            if not line:
                raise PageLost
            try:
                reply = _Reply.model_validate_json(line)
            except ValidationError:
                log.warning("%s wrote a line qbot can't read; its browser is discarded", self._name)
                raise PageLost from None
        if reply.ok and reply.page is not None:
            return page_of(reply.page, tuple(dict.fromkeys(reply.blocked)))
        match reply.error:
            case "timeout":
                raise PageTimedOut
            case "refused":
                acted = request.get("op") in ("click", "fill", "select")
                raise PageFailed(ACT_REFUSED if acted else UNREACHABLE)
            case str(error) if error in _WORDS:
                raise PageFailed(_WORDS[error])
            case _:
                raise PageFailed(FAILED)

    async def goto(self, url: str, *, timeout: float) -> Page:
        return await self.call({"op": "goto", "url": url, "timeout_ms": _ms(timeout)})

    async def snapshot(self) -> Page:
        return await self.call({"op": "snapshot"})

    async def click(self, n: int, *, timeout: float) -> Page:
        return await self.call({"op": "click", "n": n, "timeout_ms": _ms(timeout)})

    async def fill(self, n: int, text: str, *, timeout: float) -> Page:
        return await self.call({"op": "fill", "n": n, "text": text, "timeout_ms": _ms(timeout)})

    async def select(self, n: int, option: str, *, timeout: float) -> Page:
        request = {"op": "select", "n": n, "option": option, "timeout_ms": _ms(timeout)}
        return await self.call(request)

    async def close(self) -> None:
        self._forget(self)
        self._process.kill()
        with contextlib.suppress(Exception):
            await asyncio.wait_for(self._process.wait(), 10)
        with contextlib.suppress(DockerError):
            await self._docker(["rm", "-f", self._name])


class DockerBrowserDriver:
    """The service's Browser: a container per Task, through the Docker CLI."""

    def __init__(
        self,
        *,
        proxy_port: int = DEFAULT_PROXY_PORT,
        docker: Callable[[Sequence[str]], Awaitable[str]] = real_docker,
        spawn: Callable[[Sequence[str]], Awaitable[BrowserProcess]] = spawn_browser,
        names: BrowserNames | None = None,
        image: str = BROWSER_IMAGE,
        relay_image: str = AGENT_IMAGE,
        code_hash: Callable[[], str] = browser_code_hash,
        proxy: BrowserProxy | None = None,
        proxy_host: str = "127.0.0.1",
    ) -> None:
        self.proxy_port = proxy_port
        self.names = names or browser_names()
        self.image = image
        self.relay_image = relay_image
        self.proxy = proxy if proxy is not None else BrowserProxy()
        self._proxy_host = proxy_host
        self._docker = docker
        self._spawn = spawn
        self._code_hash = code_hash
        self._relay_started = False
        self._sessions: set[ContainerSession] = set()
        # One Task at a time makes sure of Docker, the networks, the relay and the proxy: two
        # first pages at once mustn't each remove the relay the other just started.
        self._preparing = asyncio.Lock()

    async def prepare(self) -> None:
        """Docker running, today's image, the proxy listening, the internal network and the
        relay; or `PageFailed` saying what to do. One call at a time."""
        async with self._preparing:
            await self._prepare()

    async def _prepare(self) -> None:
        docker = self._docker
        try:
            await docker(["version", "--format", "{{.Server.Version}}"])
        except DockerError:
            raise PageFailed(BROWSER_DOCKER_DOWN) from None
        try:
            labels = await docker(
                ["image", "inspect", "--format", "{{json .Config.Labels}}", self.image]
            )
        except DockerError:
            raise PageFailed(browser_image_missing(self.image)) from None
        try:
            parsed: object = json.loads(labels)
        except ValueError:
            parsed = None
        label = parsed.get(BROWSER_CODE_LABEL) if isinstance(parsed, dict) else None  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
        if label != self._code_hash():
            raise PageFailed(STALE_BROWSER_IMAGE)
        try:
            await self.proxy.start(self._proxy_host, self.proxy_port)
        except OSError:
            raise PageFailed(
                f"The Browser's proxy couldn't listen on port {self.proxy_port}."
            ) from None
        try:
            await self._ensure_network(self.names.network, internal=True)
            await self._ensure_network(self.names.egress_network, internal=False)
            await self._ensure_relay()
        except DockerError as error:
            raise PageFailed(
                f"Docker couldn't make the Browser's network or its relay ({error})."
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
            raise PageFailed(
                f"The Docker network {name} isn't internal, so the Browser could reach anywhere "
                f"on it. Remove it (docker network rm {name}) and qbot makes it again."
            )

    async def _ensure_relay(self) -> None:
        relay = self.names.relay
        if self._relay_started:
            try:
                running = await self._docker(["inspect", "--format", "{{.State.Running}}", relay])
                if running.strip() == "true":
                    return
            except DockerError:
                pass
        with contextlib.suppress(DockerError):
            await self._docker(["rm", "-f", relay])
        await self._docker(relay_run_args(self.proxy_port, self.names, self.relay_image))
        await self._docker(relay_connect_args(self.names))
        await self._relay_listening()
        self._relay_started = True

    async def _relay_listening(self) -> None:
        """Waits until the relay listens: Chromium takes a proxy it couldn't reach as bad for
        minutes, so the first page must not race the relay's start."""
        for _ in range(RELAY_TRIES):
            try:
                await self._docker(relay_probe_args(self.names))
                return
            except DockerError:
                await asyncio.sleep(RELAY_WAIT)
        raise PageFailed("The Browser's relay didn't start. Check Docker Desktop.")

    async def start(self, task_id: str) -> ContainerSession:
        await self.prepare()
        spec = browser_container_spec(task_id, self.names, self.image)
        with contextlib.suppress(DockerError):
            await self._docker(["rm", "-f", spec.name])  # One left by an earlier run of the app.
        try:
            process = await self._spawn(browser_run_args(spec))
        except OSError:
            raise PageFailed(BROWSER_DOCKER_DOWN) from None
        session = ContainerSession(process, spec.name, self._docker, self._sessions.discard)
        self._sessions.add(session)
        return session

    async def aclose(self) -> None:
        for session in list(self._sessions):
            await session.close()
        self._sessions.clear()
        await self.proxy.aclose()


if __name__ == "__main__":
    print(browser_code_hash())
