"""The qbot app: the FastAPI process that serves the API and the built UI (ADR-0005)."""

from collections.abc import Sequence
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from qbot.auth.ceremonies import Ceremonies
from qbot.auth.guard import local_only
from qbot.db import Database
from qbot.deps import Clock, utc_now
from qbot.routing import include_area_routers
from qbot.secret_store import SecretStore
from qbot.secret_store.keychain import KeychainSecretStore
from qbot.settings import Settings
from qbot.ui import mount_ui


async def _validation_error(_: Request, error: Exception) -> JSONResponse:
    # FastAPI's default answer repeats what was sent, which may be a pasted secret: leave it out.
    errors: Sequence[Any] = error.errors() if isinstance(error, RequestValidationError) else []
    detail = [{key: e.get(key) for key in ("loc", "msg", "type")} for e in errors]
    return JSONResponse({"detail": detail}, status_code=422)


def create_app(
    settings: Settings | None = None,
    *,
    secret_store: SecretStore | None = None,
    clock: Clock | None = None,
) -> FastAPI:
    """The app, with its database migrated. Tests pass temp `settings` and fakes; the service
    passes nothing and gets `Settings.from_env()`, the Keychain and the real clock."""
    settings = settings if settings is not None else Settings.from_env()
    database = Database(settings.db_path)
    database.migrate()

    app = FastAPI(title="qbot", openapi_url=None, docs_url=None, redoc_url=None)
    app.state.settings = settings
    app.state.database = database
    app.state.secret_store = secret_store if secret_store is not None else KeychainSecretStore()
    app.state.clock = clock if clock is not None else utc_now
    app.state.ceremonies = Ceremonies()
    app.middleware("http")(local_only(settings))
    app.add_exception_handler(RequestValidationError, _validation_error)

    @app.get("/api/health")
    def health() -> dict[str, str]:  # pyright: ignore[reportUnusedFunction]
        return {"status": "ok"}

    include_area_routers(app)
    mount_ui(app, settings.web_dist)
    return app
