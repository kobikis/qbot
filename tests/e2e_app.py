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
"""

import os
import shutil
from pathlib import Path

from fastapi import FastAPI
from langchain_core.language_models import BaseChatModel

import support.approval_area
from qbot.agent.fake_model import demo_model
from qbot.agent.protocol import TaskRequest
from qbot.app import create_app
from qbot.gateway.tools import ToolRegistry, discover_tools
from qbot.settings import Settings
from qbot.tasks.runner import InProcessAgentRunner
from support.fakes import MemorySecretStore
from support.proposing_model import ProposingChatModel, send_call

# Seconds before each fake model turn, so the e2e tests see the Task working.
MODEL_DELAY = 0.8
_demo = demo_model(delay=MODEL_DELAY)
SEND = "Send a message:"


def _model(request: TaskRequest) -> BaseChatModel:
    if request.text.startswith(SEND):
        text = request.text.removeprefix(SEND).strip()[:500] or "Hello."
        return ProposingChatModel(calls=[send_call("send-1", "Dana", text)])
    return _demo(request)


def create_e2e_app() -> FastAPI:
    settings = Settings.from_env()
    if os.environ.get("QBOT_DATA_DIR") is None or settings.data_dir == Settings().data_dir:
        raise SystemExit("The e2e app needs its own QBOT_DATA_DIR.")
    shutil.rmtree(settings.data_dir, ignore_errors=True)
    Path(settings.data_dir).mkdir(parents=True)
    return create_app(
        settings,
        secret_store=MemorySecretStore(),
        agent_runner=lambda gateway: InProcessAgentRunner(gateway, _model),
        gateway_tools=ToolRegistry(
            [*discover_tools().all(), *discover_tools(support.approval_area).all()]
        ),
    )
