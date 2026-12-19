"""Where qbot keeps its data and how it is reached: read once at start, from QBOT_* env vars.

Only what every area needs lives here. An area with its own knobs reads them in its own module
(from env, or from its own table once the Owner sets them in the UI), so this stays small.
"""

import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

# src/qbot/settings.py -> the repo root, where `make web` builds the UI into web/dist.
REPO_ROOT = Path(__file__).resolve().parents[2]

DEFAULT_PORT = 3100

# WebAuthn needs a domain, not an IP address, so the UI is used at http://localhost:<port>.
# The server still binds 127.0.0.1 only.
UI_HOSTNAME = "localhost"


def _default_data_dir() -> Path:
    return Path.home() / ".local" / "share" / "qbot"


@dataclass(frozen=True)
class Settings:
    """qbot's settings. Tests build one with a temp `data_dir`; the service uses `from_env()`."""

    data_dir: Path = field(default_factory=_default_data_dir)
    port: int = DEFAULT_PORT
    # The port the browser uses, when it isn't `port`: in `make dev`, Vite's, which proxies /api.
    ui_port: int | None = None
    web_dist: Path = REPO_ROOT / "web" / "dist"

    @property
    def db_path(self) -> Path:
        """The one SQLite database with all Owner data (ADR-0002)."""
        return self.data_dir / "qbot.db"

    @property
    def origin(self) -> str:
        """The only origin the UI is served from, and the one passkeys are bound to."""
        return f"http://{UI_HOSTNAME}:{self.ui_port or self.port}"

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> Settings:
        """QBOT_DATA_DIR (~/.local/share/qbot), QBOT_PORT (3100), QBOT_UI_PORT (QBOT_PORT),
        QBOT_WEB_DIST (web/dist)."""
        values = os.environ if env is None else env
        settings = cls()
        data_dir = values.get("QBOT_DATA_DIR")
        port = values.get("QBOT_PORT")
        ui_port = values.get("QBOT_UI_PORT")
        web_dist = values.get("QBOT_WEB_DIST")
        return cls(
            data_dir=Path(data_dir).expanduser() if data_dir else settings.data_dir,
            port=int(port) if port else settings.port,
            ui_port=int(ui_port) if ui_port else None,
            web_dist=Path(web_dist) if web_dist else settings.web_dist,
        )
