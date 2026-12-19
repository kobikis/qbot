"""The Owner's time zone, the one every area tells days and times in: Schedules, Watches,
To-dos' "today", and the "Today is …" line of each Task's system prompt."""

import os
from collections.abc import Mapping
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


def owner_time_zone(env: Mapping[str, str] | None = None) -> str:
    """The Owner's IANA time zone: `QBOT_TIME_ZONE`, else this Mac's, else UTC."""
    configured = (os.environ if env is None else env).get("QBOT_TIME_ZONE", "").strip()
    candidates = [configured]
    try:
        link = str(Path("/etc/localtime").resolve())
        candidates.append(link.partition("zoneinfo/")[2])
    except OSError:
        pass
    for name in candidates:
        if name:
            try:
                ZoneInfo(name)
            except ZoneInfoNotFoundError, ValueError:
                continue
            return name
    return "UTC"


def owner_zone() -> ZoneInfo:
    """`owner_time_zone` as a zone."""
    return ZoneInfo(owner_time_zone())
