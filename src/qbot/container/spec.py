"""The agent's container, field by field (ADR-0001): what the tests assert, and all `docker run`
is told. Ported from software-factory's assistant-container.ts, without its mounts.

- A non-root user, a read-only root filesystem, every capability dropped, no new privileges,
  `--init`, and memory, CPU and process limits. A tmpfs `/tmp` is its only writable place.
- **No mounts, no env, no published port.** Its one input is stdin (the Task, with its key).
- Its network is `qbot-agent`, made `--internal`: no route out, not even to the Mac. The relay
  (`qbot-agent-relay`) is on it as `qbot-gateway`, and on its own egress network, and passes TCP
  to the gateway's port on the Mac only (`qbot.agent.relay`).
"""

import re
from dataclasses import dataclass, field

from qbot.agent.protocol import GATEWAY_HOST

AGENT_IMAGE = "qbot-agent"
# The image's own non-root user (docker/agent.Dockerfile).
AGENT_USER = "10001:10001"
AGENT_COMMAND = ("python", "-m", "qbot.agent")


@dataclass(frozen=True)
class ContainerNames:
    container_prefix: str = "qbot-agent-task"
    network: str = "qbot-agent"
    egress_network: str = "qbot-agent-egress"
    relay: str = "qbot-agent-relay"


def container_names(suffix: str = "") -> ContainerNames:
    """Today's names, with `suffix` on each, so a second runner (the smoke test's) never touches
    the live agent's."""
    if suffix == "":
        return ContainerNames()
    if not re.fullmatch(r"-[a-z0-9][a-z0-9_.-]*", suffix):
        raise ValueError("A name suffix is a dash, then lowercase letters, digits, _, . or -.")
    names = ContainerNames()
    return ContainerNames(
        container_prefix=names.container_prefix + suffix,
        network=names.network + suffix,
        egress_network=names.egress_network + suffix,
        relay=names.relay + suffix,
    )


@dataclass(frozen=True)
class AgentContainerSpec:
    name: str
    image: str
    network: str
    command: tuple[str, ...] = AGENT_COMMAND
    user: str = AGENT_USER
    env: dict[str, str] = field(default_factory=dict[str, str])
    mounts: tuple[str, ...] = ()
    published_ports: tuple[str, ...] = ()
    read_only: bool = True
    cap_drop: tuple[str, ...] = ("ALL",)
    security_opt: tuple[str, ...] = ("no-new-privileges",)
    init: bool = True
    memory: str = "1g"
    cpus: str = "1"
    pids_limit: int = 256
    tmpfs: tuple[tuple[str, str], ...] = (("/tmp", "rw,noexec,nosuid,nodev,size=64m"),)  # noqa: S108


def agent_container_spec(
    task_id: str, names: ContainerNames, image: str = AGENT_IMAGE
) -> AgentContainerSpec:
    if not re.fullmatch(r"[a-z0-9]{1,64}", task_id):
        raise ValueError("A Task id is lowercase letters and digits.")
    return AgentContainerSpec(
        name=f"{names.container_prefix}-{task_id[:24]}", image=image, network=names.network
    )


def docker_run_args(spec: AgentContainerSpec) -> list[str]:
    """`docker run -i` for `spec`: everything it says and nothing more. There is no `--env`,
    `--mount`, `--volume` or `--publish` to give, because the spec has none."""
    if spec.env or spec.mounts or spec.published_ports or not spec.read_only:
        raise ValueError("The agent's container gets no env, no mounts and no ports.")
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
        *[arg for path, opts in spec.tmpfs for arg in ("--tmpfs", f"{path}:{opts}")],
        "--network",
        spec.network,
        spec.image,
        *spec.command,
    ]


def relay_run_args(gateway_port: int, names: ContainerNames, image: str = AGENT_IMAGE) -> list[str]:
    """The relay, on the egress network: Python's asyncio in the agent's own image, passing TCP
    from :8080 to host.docker.internal:`gateway_port` only. It holds nothing secret."""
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
        str(gateway_port),
    ]


def relay_connect_args(names: ContainerNames) -> list[str]:
    """Puts the relay on the agent's network, where the agent reaches it as `qbot-gateway`."""
    return ["network", "connect", "--alias", GATEWAY_HOST, names.network, names.relay]
