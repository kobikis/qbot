"""`python -m qbot`: runs the app on 127.0.0.1 only, as the launchd service `local.qbot` does: the
UI on QBOT_PORT and the gateway on QBOT_GATEWAY_PORT (`qbot.serve`)."""

from qbot.app import create_app
from qbot.gateway import gateway_port
from qbot.serve import serve
from qbot.settings import Settings


def main() -> None:
    settings = Settings.from_env()
    serve(create_app(settings), port=settings.port, gateway_port=gateway_port())


if __name__ == "__main__":
    main()
