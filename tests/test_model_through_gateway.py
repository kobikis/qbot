"""The model call over real sockets, as in the container but with no Docker: the app is served
as `python -m qbot` serves it (UI and gateway on two ports), the agent's real Claude client points
at the gateway with the Task's key, and the gateway adds the Owner's key and forwards to a fake
Anthropic server on loopback."""

import socket
import threading
import time
from collections.abc import Iterator
from typing import Any

import httpx
import pytest

from qbot.agent.model import gateway_model
from qbot.agent.protocol import GATEWAY_HOST, TaskRequest
from qbot.app import create_app
from qbot.gateway.anthropic import AnthropicUpstream
from qbot.serve import server
from qbot.settings import Settings
from qbot.tasks.runner import InProcessAgentRunner
from support.authenticator import SoftAuthenticator
from support.clients import FakeClock, register_owner
from support.fake_anthropic import ANSWER, FakeAnthropic, free_port, serving
from support.fakes import MemorySecretStore

OWNER_KEY = "sk-ant-planted-owner-key-socket"


@pytest.fixture
def gateway_resolves_to_loopback(monkeypatch: pytest.MonkeyPatch) -> None:
    """What the agent's network does in Docker: `qbot-gateway` is the relay. Here, loopback."""
    real = socket.getaddrinfo

    def getaddrinfo(host: Any, *args: Any, **kwargs: Any) -> Any:
        named = host.decode() if isinstance(host, bytes) else host
        return real("127.0.0.1" if named == GATEWAY_HOST else host, *args, **kwargs)

    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)


@pytest.fixture
def fake_anthropic() -> Iterator[tuple[FakeAnthropic, int]]:
    fake = FakeAnthropic(expected_key=OWNER_KEY)
    with serving(fake.app) as port:
        yield fake, port


@pytest.mark.usefixtures("gateway_resolves_to_loopback")
def test_a_task_on_claude_reaches_the_model_only_through_the_gateway(
    tmp_path: Any, fake_anthropic: tuple[FakeAnthropic, int]
) -> None:
    fake, fake_port = fake_anthropic
    port, gateway_port = free_port(), free_port()
    settings = Settings(data_dir=tmp_path / "data", web_dist=tmp_path / "no-ui", port=port)
    store = MemorySecretStore()
    store.write("anthropic-api-key", OWNER_KEY)
    requests: list[TaskRequest] = []

    def claude(request: TaskRequest) -> Any:
        requests.append(request)
        return gateway_model(request, gateway_url=f"http://{GATEWAY_HOST}:{gateway_port}")

    app = create_app(
        settings,
        secret_store=store,
        clock=FakeClock(),
        agent_runner=lambda gateway: InProcessAgentRunner(gateway, claude),
        anthropic=AnthropicUpstream(f"http://127.0.0.1:{fake_port}"),
    )
    served, sockets = server(app, port=port, gateway_port=gateway_port, log_level="warning")
    thread = threading.Thread(target=served.run, kwargs={"sockets": sockets}, daemon=True)
    thread.start()
    try:
        while not served.started:
            time.sleep(0.01)
        with httpx.Client(base_url=settings.origin) as ui:
            register_owner(ui, SoftAuthenticator(settings.origin))  # pyright: ignore[reportArgumentType]
            task = ui.post("/api/tasks", json={"text": "Does the gateway work?"}).json()
            view = task
            deadline = time.monotonic() + 20
            while view["status"] == "working" and time.monotonic() < deadline:
                time.sleep(0.05)
                view = ui.get(f"/api/tasks/{task['id']}").json()

            # Each port serves its own app only.
            assert ui.post("/tools/list", json={}).status_code != 200
        with httpx.Client(base_url=f"http://127.0.0.1:{gateway_port}") as other:
            assert other.get("/api/health").status_code == 403
            assert (
                other.post("/tools/list", json={}, headers={"host": GATEWAY_HOST}).status_code
                == 401
            )
    finally:
        served.should_exit = True
        thread.join(timeout=10)

    assert view["status"] == "done", view["failure"]
    assert view["answer"] == ANSWER
    assert view["plan"] == [{"text": "Answer through the gateway", "status": "in_progress"}]
    # The model server saw the Owner's key on every call (the app's routing question, then the
    # agent's two), never the Task's.
    [request] = requests
    assert fake.keys == [OWNER_KEY] * 3
    assert len(fake.classifications) == 1
    assert request.key not in str(fake.bodies)
    assert fake.bodies[0]["model"] == "claude-haiku-5-5"
