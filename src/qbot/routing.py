"""How an area's API joins the app, without editing a shared list.

Each subpackage of `qbot` may have a `routes` module. Its `router` (an APIRouter) is mounted under
`/api` behind the session check; a `public_router` is mounted without it. Only the login has one,
and `tests/test_auth.py` fails if any other route skips the session.
"""

import importlib
import pkgutil
from importlib.util import find_spec

from fastapi import APIRouter, FastAPI

import qbot
from qbot.auth.guard import SessionRequired


def _route_modules() -> list[str]:
    names: list[str] = []
    for module in sorted(pkgutil.iter_modules(qbot.__path__), key=lambda m: m.name):
        if module.ispkg and find_spec(f"qbot.{module.name}.routes") is not None:
            names.append(f"qbot.{module.name}.routes")
    return names


def include_area_routers(app: FastAPI) -> None:
    for name in _route_modules():
        module = importlib.import_module(name)
        public = getattr(module, "public_router", None)
        if isinstance(public, APIRouter):
            app.include_router(public, prefix="/api")
        private = getattr(module, "router", None)
        if isinstance(private, APIRouter):
            app.include_router(private, prefix="/api", dependencies=[SessionRequired])
