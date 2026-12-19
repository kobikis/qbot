"""Serving the built UI (ADR-0005): its files, and index.html for every page path, so the
single-page app's own routes (/notes, /settings/secrets…) load on refresh."""

from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, PlainTextResponse, Response

from qbot.auth.guard import SessionRequired


def mount_ui(app: FastAPI, dist: Path) -> None:
    """Call last, after every API router, since its catch-all matches any path."""
    root = dist.resolve()
    index = root / "index.html"

    @app.api_route(
        "/api/{rest:path}",
        methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
        dependencies=[SessionRequired],
        include_in_schema=False,
    )
    def unknown_api(rest: str) -> Response:  # pyright: ignore[reportUnusedFunction]
        # An unknown API path needs a session like any other, and never answers with the UI.
        raise HTTPException(status_code=404, detail="Not found.")

    @app.get("/{path:path}", include_in_schema=False)
    def ui(path: str) -> Response:  # pyright: ignore[reportUnusedFunction]
        if not index.is_file():
            return PlainTextResponse(
                f"qbot's UI isn't built: run `make web` (looked in {dist}).", status_code=503
            )
        candidate = (root / path).resolve()
        if path and candidate.is_file() and candidate.is_relative_to(root):
            return FileResponse(candidate)
        return FileResponse(index, headers={"Cache-Control": "no-cache"})
