"""The launchd agent that keeps qbot running on the Owner's Mac (`make install-service`).

`python -m qbot.service plist --repo … --path … --log-file …` prints the plist; the install
script writes and loads it. No secret goes in it: the app reads those from the Keychain.
"""

import argparse
import plistlib
import sys
from pathlib import Path

LABEL = "local.qbot"


def render_launch_agent(*, repo: Path, path: str, log_file: Path) -> str:
    """Starts at login and whenever qbot exits (at most every 10 s), from the repo's venv."""
    agent = {
        "Label": LABEL,
        "ProgramArguments": [str(repo / ".venv" / "bin" / "python"), "-m", "qbot"],
        "WorkingDirectory": str(repo),
        "EnvironmentVariables": {"PATH": path, "QBOT_WEB_DIST": str(repo / "web" / "dist")},
        "RunAtLoad": True,
        "KeepAlive": True,
        "ThrottleInterval": 10,
        "StandardOutPath": str(log_file),
        "StandardErrorPath": str(log_file),
    }
    return plistlib.dumps(agent).decode()


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m qbot.service")
    commands = parser.add_subparsers(dest="command", required=True)
    plist = commands.add_parser("plist", help="print the LaunchAgent plist")
    plist.add_argument("--repo", type=Path, required=True)
    plist.add_argument("--path", required=True)
    plist.add_argument("--log-file", type=Path, required=True)
    args = parser.parse_args(argv)
    sys.stdout.write(render_launch_agent(repo=args.repo, path=args.path, log_file=args.log_file))


if __name__ == "__main__":
    main()
