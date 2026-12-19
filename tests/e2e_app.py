"""The app as Playwright's e2e tests run it (web/playwright.config.ts): real, except that its
data dir starts empty and its secrets go to memory, never the Keychain.

It is only importable from tests/ (uvicorn --app-dir tests), so the service can't run it.
Later tickets wire their fakes (fake Slack…) in here.

The agent runs in-process on the scripted fake model (`qbot.agent.fake_model.demo_script`: a
Plan, then a Markdown answer), through the real gateway, slowly enough for the Chat page's live
progress to be seen. A Task whose text is `track: name = 612 $` tracks that value instead
(`support.schedule_agent`). The app's timer ticks every second, on the real clock. A spec that
needs another script adds to `_model`, which picks a script by the question's words.
"""

import os
import shutil
from pathlib import Path

from fastapi import FastAPI
from langchain_core.language_models import BaseChatModel

from qbot.agent.fake_model import demo_model
from qbot.agent.protocol import TaskRequest
from qbot.app import create_app
from qbot.settings import Settings
from qbot.tasks.runner import InProcessAgentRunner
from support.fakes import MemorySecretStore
from support.schedule_agent import track_script

# Seconds before each fake model turn, so the e2e tests see the Task working.
MODEL_DELAY = 0.8
# The timer ticks each second, so a Schedule's run starts within a second of its minute.
TIMER_SECONDS = 1.0
_demo = demo_model(delay=MODEL_DELAY)


def _model(request: TaskRequest) -> BaseChatModel:
    """`track: name = 612 $` tracks a value (in a Schedule's run); anything else is the demo."""
    return track_script(request.text, delay=MODEL_DELAY) or _demo(request)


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
        timer_seconds=TIMER_SECONDS,
    )
