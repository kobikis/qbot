"""The service's log names each request's path and never its query, over a real socket: an MCP
sign-in comes back with its code there, and a search with the Owner's words."""

import logging
import threading
import time

import httpx

from qbot.app import create_app
from qbot.serve import server
from qbot.settings import Settings
from support.agents import LinesRunner
from support.fake_anthropic import free_port
from support.fakes import MemorySecretStore


class _Lines(logging.Handler):
    def __init__(self) -> None:
        super().__init__()
        self.lines: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.lines.append(record.getMessage())


def test_a_requests_query_is_never_logged(settings: Settings) -> None:
    port, gateway_port = free_port(), free_port()
    # A fake agent: the service's own runner would replace the live agent's relay in Docker.
    app = create_app(
        settings, secret_store=MemorySecretStore(), agent_runner=lambda _: LinesRunner()
    )
    served, sockets = server(app, port=port, gateway_port=gateway_port)
    log, kept = logging.getLogger("uvicorn.access"), _Lines()
    log.addHandler(kept)
    thread = threading.Thread(target=served.run, kwargs={"sockets": sockets}, daemon=True)
    thread.start()
    try:
        while not served.started:
            time.sleep(0.01)
        with httpx.Client(base_url=f"http://127.0.0.1:{port}") as ui:
            ui.get("/settings/connections/signed-in?state=planted-state&code=planted-code")
            ui.get("/api/notes?q=planted-words")
            ui.get("/api/health")
    finally:
        served.should_exit = True
        thread.join(timeout=10)
        log.removeHandler(kept)

    paths = [line.split('"')[1] for line in kept.lines]
    assert paths == [
        "GET /settings/connections/signed-in HTTP/1.1",
        "GET /api/notes HTTP/1.1",
        "GET /api/health HTTP/1.1",
    ]
    assert "planted" not in "".join(kept.lines)
