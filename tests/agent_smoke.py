"""The agent image's smoke test (`make agent-smoke`, after `make agent-image`; CI's agent-image
job). It needs Docker, so pytest doesn't collect it.

It runs the real app (UI and gateway, as `python -m qbot` serves them) with the agent in its real
container, locked down on its internal network, and a fake Anthropic server on loopback behind
the gateway. One Task must:
- reach the model only through the gateway, which adds the (fake) Owner key;
- save its checkpoints into the app's database through the gateway;
- answer.
It runs as the service does, with a container started ahead (`qbot.container.spare`).
Then a probe container on the agent's network must reach the gateway and nothing else.

On Linux (CI) Docker's host-gateway is not the host's loopback, so a TCP forwarder on the host
passes the relay's connections to the gateway on 127.0.0.1: the gateway is unchanged.
"""

import asyncio
import json
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

import httpx

from qbot.agent.relay import relay
from qbot.app import create_app
from qbot.container.docker import DockerAgentRunner
from qbot.container.spec import AGENT_USER, container_names
from qbot.gateway.anthropic import AnthropicUpstream
from qbot.serve import server
from qbot.settings import Settings
from support.authenticator import SoftAuthenticator
from support.clients import register_owner
from support.fake_anthropic import ANSWER, FakeAnthropic, free_port, serving
from support.fakes import MemorySecretStore

OWNER_KEY = "smoke-test-anthropic-key-not-real"
NAMES = container_names("-smoke")

PROBE = """
import json, socket
def reach(host, port):
    try:
        socket.create_connection((host, port), timeout=3).close()
        return True
    except OSError:
        return False
print(json.dumps({
    "gateway": reach("qbot-gateway", 8080),
    "internet_by_ip": reach("1.1.1.1", 443),
    "internet_by_name": reach("example.com", 443),
}))
"""


def _docker(*args: str, check: bool = True) -> str:
    done = subprocess.run(["docker", *args], capture_output=True, text=True, check=False)  # noqa: S603, S607
    if check and done.returncode != 0:
        raise SystemExit(f"docker {' '.join(args[:3])} failed: {done.stderr.strip()}")
    return done.stdout


def _forwarder(public_port: int, gateway_port: int) -> None:
    """Linux only: 0.0.0.0:`public_port` -> 127.0.0.1:`gateway_port`."""

    def run() -> None:
        asyncio.run(relay(gateway_port, "127.0.0.1", listen_port=public_port))

    threading.Thread(target=run, daemon=True).start()
    time.sleep(0.5)


def _cleanup() -> None:
    for container in _docker("ps", "-aq", "--filter", f"name={NAMES.container_prefix}").split():
        _docker("rm", "-f", container, check=False)
    _docker("rm", "-f", NAMES.relay, check=False)
    _docker("network", "rm", NAMES.network, check=False)
    _docker("network", "rm", NAMES.egress_network, check=False)


def _ask(origin: str, text: str) -> dict[str, Any]:
    with httpx.Client(base_url=origin, timeout=30) as ui:
        register_owner(ui, SoftAuthenticator(origin))  # pyright: ignore[reportArgumentType]
        view = ui.post("/api/tasks", json={"text": text}).json()
        deadline = time.monotonic() + 180
        while view["status"] in ("working", "queued") and time.monotonic() < deadline:
            time.sleep(0.5)
            view = ui.get(f"/api/tasks/{view['id']}").json()
        return view


def main() -> None:
    fake = FakeAnthropic(expected_key=OWNER_KEY)
    port, gateway_port = free_port(), free_port()
    relay_port = gateway_port
    if sys.platform.startswith("linux"):
        relay_port = free_port()
        _forwarder(relay_port, gateway_port)
    data = Path(tempfile.mkdtemp(prefix="qbot-smoke-"))
    settings = Settings(data_dir=data, web_dist=data / "no-ui", port=port)
    store = MemorySecretStore()
    store.write("anthropic-api-key", OWNER_KEY)
    _cleanup()
    with serving(fake.app) as fake_port:
        app = create_app(
            settings,
            secret_store=store,
            agent_runner=lambda _: DockerAgentRunner(
                gateway_port=relay_port, names=NAMES, keep_spare=True
            ),
            anthropic=AnthropicUpstream(f"http://127.0.0.1:{fake_port}"),
        )
        served, sockets = server(app, port=port, gateway_port=gateway_port, log_level="warning")
        thread = threading.Thread(target=served.run, kwargs={"sockets": sockets}, daemon=True)
        thread.start()
        try:
            while not served.started:
                time.sleep(0.05)
            view = _ask(settings.origin, "Smoke test: answer through the gateway.")
            probe = json.loads(
                _docker(
                    "run",
                    "--rm",
                    "--network",
                    NAMES.network,
                    "--user",
                    AGENT_USER,
                    "--read-only",
                    "--cap-drop",
                    "ALL",
                    "qbot-agent",
                    "python",
                    "-c",
                    PROBE,
                )
            )
        finally:
            served.should_exit = True
            thread.join(timeout=10)
            _cleanup()

    import sqlite3

    with sqlite3.connect(settings.db_path) as db:
        saved = db.execute(
            "SELECT count(*) FROM agent_checkpoints WHERE thread_id = ?",
            (view.get("conversationId") or view["id"],),
        ).fetchone()[0]

    problems: list[str] = []
    if view["status"] != "done" or view["answer"] != ANSWER:
        problems.append(
            f"the Task didn't answer: {view['status']}: {view.get('failure')}; "
            f"notice: {view.get('notice')}"
        )
    if not fake.keys or any(key != OWNER_KEY for key in fake.keys):
        problems.append(
            "the model server didn't get the Owner's key from the gateway on every call"
        )
    if saved == 0:
        problems.append("no checkpoint was saved through the gateway")
    if probe != {"gateway": True, "internet_by_ip": False, "internet_by_name": False}:
        problems.append(f"the agent's network isn't gateway-only: {probe}")
    if problems:
        raise SystemExit("Agent smoke test FAILED: " + "; ".join(problems))
    print(
        f"Agent smoke test passed: answered through the gateway in {len(fake.keys)} model calls, "
        f"{saved} checkpoints saved, network {probe}."
    )


if __name__ == "__main__":
    main()
