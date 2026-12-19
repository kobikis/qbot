"""The app as Playwright's e2e tests run it (web/playwright.config.ts): real, except that its
data dir starts empty and its secrets go to memory, never the Keychain.

It is only importable from tests/ (uvicorn --app-dir tests), so the service can't run it.
Later tickets wire their fakes (fake Slack…) in here.

The agent runs in-process on the scripted fake model (`qbot.agent.fake_model.demo_script`: a
Plan, then a Markdown answer), through the real gateway, slowly enough for the Chat page's live
progress to be seen. A spec that needs another script swaps `_model` for one that picks a script by
the question's words.

A question starting "Send a message:" (web/e2e/inbox.spec.ts) instead calls the test-only
`send_message` tool, which is marked for approval (tests/support/approval_area): its Proposal
waits in the Inbox, and the answer says what the Owner decided.

A question with `AGENT_DOWN` in it makes the agent unable to start for `DOWN_FOR` seconds, as when
Docker Desktop stops (qbot#6): Tasks queue, the banner shows, then the queue runs. It disturbs every
Task meanwhile, so only `web/e2e/*.after.spec.ts` (run after every other spec) asks it.
"""

import os
import shutil
import time
from collections.abc import AsyncIterator
from pathlib import Path

from fastapi import FastAPI
from langchain_core.language_models import BaseChatModel

import support.approval_area
from qbot.agent.fake_model import demo_model
from qbot.agent.protocol import TaskRequest
from qbot.app import create_app
from qbot.container.docker import DOCKER_NOT_RUNNING
from qbot.gateway import Gateway
from qbot.gateway.tools import ToolRegistry, discover_tools
from qbot.settings import Settings
from qbot.tasks.runner import AgentUnavailable, InProcessAgentRunner
from support.fakes import MemorySecretStore
from support.proposing_model import ProposingChatModel, send_call
from support.todo_scripts import todo_script

# Seconds before each fake model turn, so the e2e tests see the Task working.
MODEL_DELAY = 0.8
_demo = demo_model(delay=MODEL_DELAY)
SEND = "Send a message:"
# Scripts that know some questions by their words (each returns None for any other); the rest get
# the demo script.
_SCRIPTS = [todo_script]


def _model(request: TaskRequest) -> BaseChatModel:
    if request.text.startswith(SEND):
        text = request.text.removeprefix(SEND).strip()[:500] or "Hello."
        return ProposingChatModel(calls=[send_call("send-1", "Dana", text)])
    for script in _SCRIPTS:
        model = script(request, delay=MODEL_DELAY)
        if model is not None:
            return model
    return _demo(request)


AGENT_DOWN = "(agent down)"
DOWN_FOR = 6.0
# How often the app asks whether the agent is back (the service: every 5 seconds).
RETRY_EVERY = 0.5


class E2EAgent:
    def __init__(self, gateway: Gateway) -> None:
        self._inner = InProcessAgentRunner(gateway, _model)
        self._down_until = 0.0
        self._downed: set[str] = set()

    async def prepare(self) -> None:
        if time.monotonic() < self._down_until:
            raise AgentUnavailable(DOCKER_NOT_RUNNING)

    async def run(self, request: TaskRequest) -> AsyncIterator[str]:
        if AGENT_DOWN in request.text and request.task_id not in self._downed:
            self._downed.add(request.task_id)
            self._down_until = time.monotonic() + DOWN_FOR
        await self.prepare()
        async for line in self._inner.run(request):
            yield line


def create_e2e_app() -> FastAPI:
    settings = Settings.from_env()
    if os.environ.get("QBOT_DATA_DIR") is None or settings.data_dir == Settings().data_dir:
        raise SystemExit("The e2e app needs its own QBOT_DATA_DIR.")
    shutil.rmtree(settings.data_dir, ignore_errors=True)
    Path(settings.data_dir).mkdir(parents=True)
    app = create_app(
        settings,
        secret_store=MemorySecretStore(),
        agent_runner=E2EAgent,
        gateway_tools=ToolRegistry(
            [*discover_tools().all(), *discover_tools(support.approval_area).all()]
        ),
    )
    app.state.tasks.retry_every = RETRY_EVERY
    return app
