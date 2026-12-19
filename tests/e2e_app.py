"""The app as Playwright's e2e tests run it (web/playwright.config.ts): real, except that its
data dir starts empty and its secrets go to memory, never the Keychain.

It is only importable from tests/ (uvicorn --app-dir tests), so the service can't run it.
Later tickets wire their fakes (fake Slack…) in here.

The agent runs in-process on the scripted fake model (`qbot.agent.fake_model.demo_script`: a
Plan, then a Markdown answer), through the real gateway, slowly enough for the Chat page's live
progress to be seen. A spec that needs another script swaps `_model` for one that picks a script by
the question's words.

A question with `THROUGH_GATEWAY` in it runs on the agent's real Claude or Ollama client instead
(whichever Settings → Model names), through the gateway to a fake Anthropic and a fake Ollama in
this process (tests/support/fake_anthropic.py, fake_ollama.py). Any loopback address reaches the
fake Ollama. The Keychain stand-in reads a fake Anthropic API key when none is saved, so those
Tasks work whatever other specs do to Settings → Secrets, and specs that expect no secrets still
see none listed.
"""

import os
import shutil
from pathlib import Path

import httpx
from fastapi import FastAPI
from langchain_core.language_models import BaseChatModel

from qbot.agent.fake_model import demo_model
from qbot.agent.protocol import TaskRequest
from qbot.app import create_app
from qbot.gateway import Gateway
from qbot.gateway.anthropic import AnthropicUpstream
from qbot.settings import Settings
from qbot.tasks.runner import InProcessAgentRunner, ModelFactory, through_gateway
from support.fake_anthropic import FakeAnthropic
from support.fake_ollama import FakeOllama
from support.fakes import MemorySecretStore

# Seconds before each fake model turn, so the e2e tests see the Task working.
MODEL_DELAY = 0.8
_model = demo_model(delay=MODEL_DELAY)
THROUGH_GATEWAY = "[through the gateway]"
# 12,000 tokens in and 500 out a call: $0.029 a call on Sonnet 5.5.
FAKE_USAGE = {"input_tokens": 12_000, "output_tokens": 500}


class E2eSecretStore(MemorySecretStore):
    """Secrets in memory, with a fake Anthropic API key until one is saved."""

    def read(self, name: str) -> str | None:
        value = super().read(name)
        if value is None and name == "anthropic-api-key":
            return "sk-ant-api03-e2e-fake"
        return value


def _models(gateway: Gateway) -> ModelFactory:
    real = through_gateway(gateway)

    def model(request: TaskRequest) -> BaseChatModel:
        return real(request) if THROUGH_GATEWAY in request.text else _model(request)

    return model


def create_e2e_app() -> FastAPI:
    settings = Settings.from_env()
    if os.environ.get("QBOT_DATA_DIR") is None or settings.data_dir == Settings().data_dir:
        raise SystemExit("The e2e app needs its own QBOT_DATA_DIR.")
    shutil.rmtree(settings.data_dir, ignore_errors=True)
    Path(settings.data_dir).mkdir(parents=True)
    return create_app(
        settings,
        secret_store=E2eSecretStore(),
        agent_runner=lambda gateway: InProcessAgentRunner(gateway, _models(gateway)),
        anthropic=AnthropicUpstream(
            transport=httpx.ASGITransport(FakeAnthropic(usage=FAKE_USAGE).app)
        ),
        ollama_transport=httpx.ASGITransport(FakeOllama().app),
    )
