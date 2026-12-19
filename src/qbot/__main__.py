"""`python -m qbot`: runs the app on 127.0.0.1 only, as the launchd service `local.qbot` does."""

import uvicorn

from qbot.app import create_app
from qbot.settings import Settings

BIND_HOST = "127.0.0.1"


def main() -> None:
    settings = Settings.from_env()
    uvicorn.run(create_app(settings), host=BIND_HOST, port=settings.port)


if __name__ == "__main__":
    main()
