import os
import plistlib
import subprocess
import sys
from pathlib import Path

import pytest

from qbot.service import LABEL, render_launch_agent

REPO = Path(__file__).resolve().parents[1]
INSTALL = REPO / "scripts" / "install-service.sh"


def test_the_launch_agent_runs_qbot_keeps_it_alive_and_the_mac_awake(tmp_path: Path) -> None:
    agent = plistlib.loads(
        render_launch_agent(
            repo=Path("/Users/o/qbot"), path="/usr/bin:/bin", log_file=tmp_path / "q.log"
        ).encode()
    )

    assert agent["Label"] == LABEL == "local.qbot"
    # Through caffeinate: the Mac stays awake on power while qbot runs (qbot#74).
    assert agent["ProgramArguments"] == [
        "/usr/bin/caffeinate",
        "-i",
        "-s",
        "/Users/o/qbot/.venv/bin/python",
        "-m",
        "qbot",
    ]
    assert agent["WorkingDirectory"] == "/Users/o/qbot"
    assert agent["RunAtLoad"] is True
    assert agent["KeepAlive"] is True
    assert agent["StandardErrorPath"] == str(tmp_path / "q.log")
    assert agent["EnvironmentVariables"]["PATH"] == "/usr/bin:/bin"


def _fake_launchctl(tmp_path: Path) -> tuple[dict[str, str], Path]:
    """A launchctl that only records its arguments, first on PATH as well as in QBOT_LAUNCHCTL."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    calls = tmp_path / "launchctl-calls"
    fake = bin_dir / "launchctl"
    fake.write_text(f'#!/bin/sh\necho "$@" >> "{calls}"\n[ "$1" != print ]\n')
    fake.chmod(0o755)
    home = tmp_path / "home"
    home.mkdir()
    env = {
        **os.environ,
        "HOME": str(home),
        "PATH": f"{bin_dir}:{os.environ['PATH']}",
        "QBOT_LAUNCHCTL": str(fake),
    }
    return env, calls


macos_only = pytest.mark.skipif(sys.platform != "darwin", reason="launchd is macOS only")


@macos_only
def test_a_dry_run_shows_the_plist_and_changes_nothing(tmp_path: Path) -> None:
    env, calls = _fake_launchctl(tmp_path)

    done = subprocess.run(  # noqa: S603
        [str(INSTALL), "--dry-run", "--no-build"], env=env, capture_output=True, text=True
    )

    assert done.returncode == 0, done.stderr
    assert "<string>local.qbot</string>" in done.stdout
    assert not calls.exists()
    assert not (tmp_path / "home" / "Library").exists()


@macos_only
def test_installing_writes_the_plist_and_loads_it(tmp_path: Path) -> None:
    env, calls = _fake_launchctl(tmp_path)

    done = subprocess.run(  # noqa: S603
        [str(INSTALL), "--no-build"], env=env, capture_output=True, text=True
    )

    assert done.returncode == 0, done.stderr
    plist = tmp_path / "home" / "Library" / "LaunchAgents" / "local.qbot.plist"
    assert plistlib.loads(plist.read_bytes())["Label"] == "local.qbot"
    assert f"bootstrap gui/{os.getuid()} {plist}" in calls.read_text()
    assert "Installed local.qbot" in done.stdout
