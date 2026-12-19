"""The qbot app: the FastAPI process that serves the API and the built UI (ADR-0005)."""

import os
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import PlainTextResponse
from fastapi.staticfiles import StaticFiles

# src/qbot/app.py -> the repo root, where `make web` builds the UI into web/dist.
_REPO_ROOT = Path(__file__).resolve().parents[2]


def default_web_dist() -> Path:
    """Where the built UI is: QBOT_WEB_DIST if set, else the repo's web/dist."""
    configured = os.environ.get("QBOT_WEB_DIST")
    return Path(configured) if configured else _REPO_ROOT / "web" / "dist"


def create_app(web_dist: Path | None = None) -> FastAPI:
    app = FastAPI(title="qbot")

    @app.get("/api/health")
    def health() -> dict[str, str]:  # pyright: ignore[reportUnusedFunction]
        return {"status": "ok"}

    dist = web_dist if web_dist is not None else default_web_dist()
    if (dist / "index.html").is_file():
        # Mounted last, so /api routes win over the UI's files.
        app.mount("/", StaticFiles(directory=dist, html=True), name="ui")
    else:

        @app.get("/", response_class=PlainTextResponse, status_code=503)
        def ui_not_built() -> str:  # pyright: ignore[reportUnusedFunction]
            return f"qbot's UI isn't built: run `make web` (looked in {dist})."

    return app
