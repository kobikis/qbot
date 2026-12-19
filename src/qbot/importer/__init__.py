"""Import from software-factory (qbot#22): run once at cutover with
`make import-from-software-factory`, it copies the Assistant's data into qbot's database.

It reads software-factory's folders read-only (`sources.py`): the Assistant's Notes and Lists
with their files, Facts and Memory; the Foreman checkpoint's to-dos, Schedules (with their
tracked values), Watches and MCP connections (addresses and tool switches); and the Brain's
Assistant skills. No secret is ever read or written: the Owner pastes tokens again in Settings.
Old Conversations and Task history stay behind. Imported Schedules and Watches start paused.
Running it again imports nothing twice; a dry run says what a real run would do.
"""

from qbot.importer.run import Report, run_import
from qbot.importer.sources import Sources

__all__ = ["Report", "Sources", "run_import"]
