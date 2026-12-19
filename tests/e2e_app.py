"""The app as Playwright's e2e tests run it (web/playwright.config.ts): real, except that its
data dir starts empty and its secrets go to memory, never the Keychain.

It is only importable from tests/ (uvicorn --app-dir tests), so the service can't run it.
Later tickets wire their fakes (the scripted model, fake Slack…) in here.
"""

import os
import shutil
from pathlib import Path

from fastapi import FastAPI

from qbot.app import create_app
from qbot.settings import Settings
from support.fakes import MemorySecretStore


def create_e2e_app() -> FastAPI:
    settings = Settings.from_env()
    if os.environ.get("QBOT_DATA_DIR") is None or settings.data_dir == Settings().data_dir:
        raise SystemExit("The e2e app needs its own QBOT_DATA_DIR.")
    shutil.rmtree(settings.data_dir, ignore_errors=True)
    Path(settings.data_dir).mkdir(parents=True)
    return create_app(settings, secret_store=MemorySecretStore())
