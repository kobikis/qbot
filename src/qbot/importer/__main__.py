"""`python -m qbot.importer [--dry-run] [--assistant DIR] [--checkpoint FILE] [--skills DIR]`:
the import from software-factory (`make import-from-software-factory`), into the qbot whose data
folder is QBOT_DATA_DIR (~/.local/share/qbot). Without the flags it reads software-factory's
folders where software-factory keeps them on this Mac.
"""

import argparse
import sys
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import TextIO

from qbot.importer.run import run_import
from qbot.importer.sources import Sources
from qbot.settings import Settings


def main(
    argv: Sequence[str] | None = None,
    *,
    env: Mapping[str, str] | None = None,
    out: TextIO = sys.stdout,
) -> int:
    defaults = Sources()
    parser = argparse.ArgumentParser(
        prog="make import-from-software-factory",
        description="Import software-factory's Assistant data into qbot (once, at cutover).",
    )
    parser.add_argument(
        "--dry-run", action="store_true", help="say what a real run would do; write nothing"
    )
    parser.add_argument(
        "--assistant",
        type=Path,
        default=defaults.assistant,
        help=f"the Assistant's data folder (default {defaults.assistant})",
    )
    parser.add_argument(
        "--checkpoint",
        type=Path,
        default=defaults.checkpoint,
        help=f"the Foreman's checkpoint (default {defaults.checkpoint})",
    )
    parser.add_argument(
        "--skills",
        type=Path,
        default=defaults.skills,
        help=f"the Brain's Assistant skills (default {defaults.skills})",
    )
    given = parser.parse_args(argv)
    sources = Sources(
        assistant=given.assistant.expanduser(),
        checkpoint=given.checkpoint.expanduser(),
        skills=given.skills.expanduser(),
    )
    data_dir = Settings.from_env(env).data_dir
    report = run_import(sources, data_dir, clock=lambda: datetime.now(UTC), dry_run=given.dry_run)
    print("\n".join([*report.lines(), "", f"qbot's data folder: {data_dir}"]), file=out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
