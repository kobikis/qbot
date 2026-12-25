"""The agent's container (ADR-0001): no secret and no Owner data in its env, arguments or files,
locked down, on an internal network whose only exit is the relay to the gateway. Docker itself
is faked: these tests never run it (the CI job and `make agent-smoke` do)."""

import asyncio
import json
import re
import sys
import time
from collections.abc import AsyncIterator, Sequence
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from qbot.agent.protocol import ModelChoice, TaskRequest
from qbot.container.code_hash import CODE_LABEL, agent_code_hash, image_files
from qbot.container.docker import (
    DOCKER_NOT_RUNNING,
    STALE_IMAGE,
    AgentProcess,
    DockerAgentRunner,
    DockerError,
    docker_cli_env,
    image_missing,
    network_not_internal,
    spawn_docker,
)
from qbot.container.spec import (
    AgentContainerSpec,
    agent_container_spec,
    container_names,
    docker_run_args,
)
from qbot.settings import Settings
from qbot.tasks.runner import AgentUnavailable, InProcessAgentRunner, runner_from_env
from qbot.tasks.service import WAITING
from support.authenticator import SoftAuthenticator
from support.clients import local_client, register_owner
from support.fakes import MemorySecretStore
from support.gateway import make_gateway

REPO = Path(__file__).resolve().parents[1]
PLANTED = "sk-ant-planted-secret-4242"
CODE = "c0de" * 16


class FakeDocker:
    """The Docker CLI: answers by command, records every call."""

    def __init__(self, *, running: bool = True, label: str | None = CODE, internal: str = "true"):
        self.calls: list[list[str]] = []
        self.running = running
        self.label = label
        self.internal = internal
        self.networks: set[str] = set()

    async def __call__(self, args: Sequence[str]) -> str:
        self.calls.append(list(args))
        match list(args):
            case ["version", *_]:
                if not self.running:
                    raise DockerError("Cannot connect to the Docker daemon")
                return "29.0.0"
            case ["image", "inspect", *_]:
                if self.label is None:
                    raise DockerError("No such image")
                return json.dumps({CODE_LABEL: self.label})
            case ["network", "inspect", _, _, name]:
                if name not in self.networks:
                    raise DockerError("network not found")
                return self.internal
            case ["network", "create", *rest]:
                self.networks.add(rest[-1])
                return ""
            case _:
                return ""


class FakeProcess:
    """`docker run -i`: records stdin, writes the agent's lines."""

    def __init__(self, args: Sequence[str], lines: list[bytes]) -> None:
        self.args = list(args)
        self.stdin = b""
        self.lines = lines
        self.returncode: int | None = None

    async def send(self, data: bytes) -> None:
        self.stdin += data

    async def stdout_lines(self) -> AsyncIterator[bytes]:
        for line in self.lines:
            yield line

    async def wait(self) -> int:
        self.returncode = 0
        return 0

    def kill(self) -> None:
        self.returncode = -9


class Containers:
    def __init__(self, docker: FakeDocker) -> None:
        self.docker = docker
        self.processes: list[FakeProcess] = []
        self.lines = [b'{"type": "answer", "text": "Done."}\n']

    async def spawn(self, args: Sequence[str]) -> FakeProcess:
        process = FakeProcess(args, self.lines)
        self.processes.append(process)
        return process

    def runner(self) -> DockerAgentRunner:
        return DockerAgentRunner(
            gateway_port=3180, docker=self.docker, spawn=self.spawn, code_hash=lambda: CODE
        )


def _ended(
    client: TestClient, task_id: str, settled: tuple[str, ...] = ("queued", "done", "failed")
) -> dict[str, object]:
    """The Task once its status is one of `settled`."""
    for _ in range(500):
        view = client.get(f"/api/tasks/{task_id}").json()
        if view["status"] in settled:
            return view
        import time

        time.sleep(0.01)
    raise AssertionError(f"The Task didn't get to {settled}.")


def _task(
    settings: Settings,
    authenticator: SoftAuthenticator,
    containers: Containers,
    store: MemorySecretStore | None = None,
    settled: tuple[str, ...] = ("queued", "done", "failed"),
) -> dict[str, object]:
    return _task_and_agent(settings, authenticator, containers, store, settled)[0]


def _task_and_agent(
    settings: Settings,
    authenticator: SoftAuthenticator,
    containers: Containers,
    store: MemorySecretStore | None = None,
    settled: tuple[str, ...] = ("queued", "done", "failed"),
) -> tuple[dict[str, object], dict[str, object]]:
    """The Task once it ended or queued, and the agent's status (`GET /api/agent`) then."""
    with local_client(
        settings, secret_store=store, agent_runner=lambda _: containers.runner()
    ) as client:
        register_owner(client, authenticator)
        asked = client.post("/api/tasks", json={"text": "What's on today?"}).json()
        return _ended(client, asked["id"], settled), client.get("/api/agent").json()


def test_the_agent_process_has_no_secret_in_its_env_arguments_or_files(
    settings: Settings, authenticator: SoftAuthenticator, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = MemorySecretStore()
    store.write("anthropic-api-key", PLANTED)
    store.write("telegram-bot", PLANTED + "-tg")
    monkeypatch.setenv("ANTHROPIC_API_KEY", PLANTED)
    monkeypatch.setenv("QBOT_DATA_DIR", str(settings.data_dir))
    containers = Containers(FakeDocker())

    view = _task(settings, authenticator, containers, store)

    assert view["answer"] == "Done."
    [process] = containers.processes
    every_arg = " ".join(process.args) + " ".join(" ".join(c) for c in containers.docker.calls)
    # Arguments: no secret, no data dir, no env, no mounts, no ports.
    assert PLANTED not in every_arg
    assert str(settings.data_dir) not in every_arg
    for flag in ("-e", "--env", "--env-file", "-v", "--volume", "--mount", "-p", "--publish"):
        assert flag not in process.args
    # The Docker CLI's own env: where Docker is, nothing else of the app's.
    assert PLANTED not in json.dumps(docker_cli_env())
    assert "QBOT_DATA_DIR" not in docker_cli_env()
    # stdin: the Task and its own gateway key, never the Owner's secrets.
    request = TaskRequest.model_validate_json(process.stdin)
    assert PLANTED not in process.stdin.decode()
    assert re.fullmatch(r"[0-9a-f]{64}", request.key)
    assert request.text == "What's on today?"


def test_the_container_is_locked_down() -> None:
    names = container_names()
    args = docker_run_args(
        AgentContainerSpec(name="qbot-agent-task-1", image="qbot-agent", network=names.network)
    )

    assert args[:3] == ["run", "-i", "--rm"]
    joined = " ".join(args)
    for expected in (
        "--user 10001:10001",
        "--read-only",
        "--cap-drop ALL",
        "--security-opt no-new-privileges",
        "--init",
        "--memory 1g",
        "--cpus 1",
        "--pids-limit 256",
        "--tmpfs /tmp:rw,noexec,nosuid,nodev,size=64m",
        "--network qbot-agent",
    ):
        assert expected in joined
    assert args[-4:] == ["qbot-agent", "python", "-m", "qbot.agent"]
    with pytest.raises(ValueError, match="no env, no mounts"):
        docker_run_args(
            AgentContainerSpec(name="x", image="qbot-agent", network="n", mounts=("/data:/data",))
        )


def test_the_agents_network_is_internal_and_the_relay_is_its_only_exit(
    settings: Settings, authenticator: SoftAuthenticator
) -> None:
    containers = Containers(FakeDocker())
    _task(settings, authenticator, containers)

    calls = containers.docker.calls
    assert ["network", "create", "--internal", "qbot-agent"] in calls
    assert ["network", "create", "qbot-agent-egress"] in calls
    relay = next(c for c in calls if c[:2] == ["run", "--detach"])
    assert relay[relay.index("--network") + 1] == "qbot-agent-egress"
    assert relay[-4:] == ["python", "-m", "qbot.agent.relay", "3180"]
    assert "host.docker.internal:host-gateway" in relay
    assert [
        "network",
        "connect",
        "--alias",
        "qbot-gateway",
        "qbot-agent",
        "qbot-agent-relay",
    ] in calls
    [process] = containers.processes
    assert process.args[process.args.index("--network") + 1] == "qbot-agent"


@pytest.mark.parametrize(
    ("docker", "words"),
    [
        (FakeDocker(running=False), DOCKER_NOT_RUNNING),
        (FakeDocker(label=None), image_missing("qbot-agent")),
        (FakeDocker(label="old" * 10), STALE_IMAGE),
    ],
)
def test_without_docker_or_on_a_missing_or_stale_image_tasks_wait_and_qbot_says_why(
    settings: Settings, authenticator: SoftAuthenticator, docker: FakeDocker, words: str
) -> None:
    containers = Containers(docker)
    view, agent = _task_and_agent(settings, authenticator, containers)

    assert (view["status"], view["notice"]) == ("queued", WAITING)
    assert agent == {"state": "down", "problem": words, "waiting": 1}
    assert containers.processes == []
    assert "make agent-image" in STALE_IMAGE


def test_a_network_that_isnt_internal_is_refused(
    settings: Settings, authenticator: SoftAuthenticator
) -> None:
    docker = FakeDocker(internal="false")
    docker.networks = {"qbot-agent", "qbot-agent-egress"}
    view, agent = _task_and_agent(settings, authenticator, Containers(docker))

    assert view["status"] == "queued"
    assert agent["problem"] == network_not_internal("qbot-agent")


def test_the_image_holds_only_the_agents_code_and_its_hash_follows_it(tmp_path: Path) -> None:
    dockerfile = (REPO / "docker" / "agent.Dockerfile").read_text()
    copied = {
        source
        for line in dockerfile.splitlines()
        if line.startswith("COPY ") and "--from=" not in line
        for source in line.split()[1:-1]
    }
    assert copied == {
        "pyproject.toml",
        "uv.lock",
        ".python-version",
        "src/qbot/__init__.py",
        "src/qbot/agent",
    }
    env_names = {
        pair.split("=")[0]
        for line in dockerfile.splitlines()
        if line.startswith("ENV ")
        for pair in line.split()[1:]
    }
    assert env_names == {
        "UV_COMPILE_BYTECODE",
        "UV_LINK_MODE",
        "UV_PYTHON_DOWNLOADS",
        "UV_PROJECT_ENVIRONMENT",
        "PATH",
        "PYTHONPATH",
        "PYTHONDONTWRITEBYTECODE",
        "PYTHONUNBUFFERED",
        "HOME",
    }
    ignore = [
        line
        for line in (REPO / "docker" / "agent.Dockerfile.dockerignore").read_text().splitlines()
        if line and not line.startswith("#")
    ]
    assert ignore[0] == "*"
    assert {line[1:] for line in ignore if line.startswith("!")} == copied
    files = image_files(REPO)
    assert "src/qbot/agent/run.py" in files
    assert not any(name.startswith(("src/qbot/gateway", "src/qbot/secret_store")) for name in files)

    # The hash changes with the agent's code, and only with what the image holds.
    for name in image_files(REPO):
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_bytes((REPO / name).read_bytes())
    before = agent_code_hash(tmp_path)
    (tmp_path / "src/qbot/gateway.py").write_text("# not in the image\n")
    assert agent_code_hash(tmp_path) == before
    (tmp_path / "src/qbot/agent/run.py").write_text("# changed\n")
    assert agent_code_hash(tmp_path) != before
    assert agent_code_hash() == agent_code_hash(REPO)


def test_the_service_runs_the_agent_in_docker_and_make_dev_runs_the_fake_in_process(
    settings: Settings, secret_store: MemorySecretStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    gateway = make_gateway(settings, secret_store)

    monkeypatch.delenv("QBOT_AGENT", raising=False)
    docker = runner_from_env(gateway, 3180)
    monkeypatch.setenv("QBOT_AGENT", "fake")
    fake = runner_from_env(gateway, 3180)

    assert isinstance(docker, DockerAgentRunner)
    assert docker.gateway_port == 3180
    assert isinstance(fake, InProcessAgentRunner)


def test_a_container_that_dies_mid_task_is_started_again_to_resume_it(
    settings: Settings, authenticator: SoftAuthenticator
) -> None:
    containers = Containers(FakeDocker())
    first_run = [b'{"type": "step", "tool": "write_todos"}\n']  # Then it is killed.
    answers = [b'{"type": "answer", "text": "Done."}\n']

    async def spawn(args: Sequence[str]) -> FakeProcess:
        process = FakeProcess(args, first_run if not containers.processes else answers)
        containers.processes.append(process)
        return process

    containers.spawn = spawn  # pyright: ignore[reportAttributeAccessIssue]
    # Queued for a moment between the two containers ("restarting"): wait for the answer.
    view = _task(settings, authenticator, containers, settled=("done", "failed"))

    assert view["answer"] == "Done."
    first, again = (TaskRequest.model_validate_json(p.stdin) for p in containers.processes)
    assert (first.resume, again.resume) == (False, True)
    assert first.key != again.key


def test_an_agent_that_writes_an_over_long_line_is_stopped_and_its_container_removed() -> None:
    """Its stdout ends early while it still runs: qbot mustn't wait on it forever."""
    docker = FakeDocker()
    # A real process standing in for `docker run -i`: one line too long, then it hangs.
    script = "import sys, time; sys.stdout.write('x' * 2_000_000 + chr(10)); sys.stdout.flush(); "
    script += "time.sleep(60)"

    async def spawn(_: Sequence[str]) -> AgentProcess:
        return await spawn_docker(["-c", script], program=sys.executable)

    runner = DockerAgentRunner(
        gateway_port=3180, docker=docker, spawn=spawn, code_hash=lambda: CODE
    )
    request = TaskRequest(
        task_id="tlong",
        thread_id="tlong",
        text="hi",
        system_prompt="",
        model=ModelChoice(provider="anthropic", name="claude"),
        key="k",
    )
    lines: list[str] = []

    async def run() -> None:
        async for line in runner.run(request):
            lines.append(line)

    started = time.monotonic()
    with pytest.raises(DockerError):
        asyncio.run(asyncio.wait_for(run(), timeout=10))

    assert time.monotonic() - started < 10
    assert lines == []
    name = agent_container_spec("tlong", container_names(), runner.image).name
    assert ["rm", "-f", name] in docker.calls


# --- The container started ahead of the next Task ---


def _request(task_id: str) -> TaskRequest:
    return TaskRequest(
        task_id=task_id,
        thread_id=task_id,
        text="hi",
        system_prompt="",
        model=ModelChoice(provider="anthropic", name="claude"),
        key=f"key-of-{task_id}",
    )


class Spares:
    """A runner that keeps a spare, on fakes."""

    def __init__(self) -> None:
        self.docker = FakeDocker()
        self.containers = Containers(self.docker)
        self.code = CODE
        self.runner = DockerAgentRunner(
            gateway_port=3180,
            docker=self.docker,
            spawn=self.containers.spawn,
            code_hash=lambda: self.code,
            keep_spare=True,
        )

    @property
    def started(self) -> list[FakeProcess]:
        return self.containers.processes

    async def until(self, count: int) -> None:
        async with asyncio.timeout(5):
            while len(self.started) < count:
                await asyncio.sleep(0.01)
        await asyncio.sleep(0.01)

    async def run(self, task_id: str) -> list[str]:
        return [line async for line in self.runner.run(_request(task_id))]


@pytest.mark.anyio
class TestSpareContainer:
    async def test_one_waits_with_nothing_in_it_and_each_task_gets_its_own(self) -> None:
        spares = Spares()
        spares.runner.start()
        await spares.until(1)
        [waiting] = spares.started
        assert waiting.stdin == b""
        # Locked down as any Task's is.
        name = waiting.args[waiting.args.index("--name") + 1]
        assert waiting.args == docker_run_args(
            AgentContainerSpec(name=name, image="qbot-agent", network="qbot-agent")
        )

        assert await spares.run("t1") == ['{"type": "answer", "text": "Done."}\n']
        assert TaskRequest.model_validate_json(waiting.stdin).task_id == "t1"

        await spares.until(2)
        await spares.run("t2")
        assert TaskRequest.model_validate_json(waiting.stdin).task_id == "t1"
        assert TaskRequest.model_validate_json(spares.started[1].stdin).task_id == "t2"
        await spares.runner.aclose()

    async def test_two_tasks_at_once_never_share_one(self) -> None:
        spares = Spares()
        spares.runner.start()
        await spares.until(1)
        await asyncio.gather(spares.run("t1"), spares.run("t2"))

        used = [TaskRequest.model_validate_json(p.stdin) for p in spares.started if p.stdin]
        assert sorted(r.task_id for r in used) == ["t1", "t2"]
        await spares.runner.aclose()

    @pytest.mark.parametrize("fault", ["exited", "older code", "too old", "dies as it is taken"])
    async def test_one_that_cant_be_trusted_is_replaced_by_the_tasks_own(
        self, fault: str, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        spares = Spares()
        spares.runner.start()
        await spares.until(1)
        [waiting] = spares.started
        match fault:
            case "exited":
                waiting.returncode = 137
            case "older code":
                spares.code = spares.docker.label = "beef" * 16
            case "too old":
                now = time.time()
                monkeypatch.setattr("qbot.container.spare.time.time", lambda: now + 3600)
            case _:

                async def gone(data: bytes) -> None:
                    raise BrokenPipeError

                monkeypatch.setattr(waiting, "send", gone)

        assert await spares.run("t1") == ['{"type": "answer", "text": "Done."}\n']
        assert waiting.stdin == b""
        assert any(p.stdin for p in spares.started[1:])
        await spares.runner.aclose()

    async def test_the_app_stopping_removes_it(self) -> None:
        spares = Spares()
        spares.runner.start()
        await spares.until(1)
        [waiting] = spares.started

        await spares.runner.aclose()

        assert waiting.returncode == -9
        name = waiting.args[waiting.args.index("--name") + 1]
        assert ["rm", "-f", name] in spares.docker.calls

    async def test_without_docker_there_is_none_and_the_task_says_why(self) -> None:
        spares = Spares()
        spares.docker.running = False
        spares.runner.start()
        with pytest.raises(AgentUnavailable) as down:
            await spares.run("t1")
        assert str(down.value) == DOCKER_NOT_RUNNING
        assert spares.started == []
        await spares.runner.aclose()
