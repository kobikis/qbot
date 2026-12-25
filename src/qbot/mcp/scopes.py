"""What an OAuth connection's sign-in may ask for: everything the server offers, or its read-only
scopes alone (qbot#98, ADR-0004 amendment). Pure.

Nothing in OAuth or MCP says which scopes only read, and servers name them their own way, so a
scope is **read-only** only when its name says so plainly, or it is one in `KNOWN_READS`, checked
against its vendor's docs. Any other counts as more than reading: a read qbot can't tell is only
one the Owner gets by giving full access, while a wrong guess the other way would hand over more
than they chose. The Owner sees the exact names before choosing, and what was granted after.
"""

import re
from dataclasses import dataclass
from typing import Literal

type Access = Literal["read-only", "full"]

# Who the Owner is, and staying signed in (a refresh token): asked for with either choice.
_GOOGLE = "https://www.googleapis.com/auth/"
SIGN_IN_SCOPES = frozenset(
    {
        "openid",
        "email",
        "profile",
        "offline_access",
        # What Google calls `email` and `profile` when it says what it granted.
        _GOOGLE + "userinfo.email",
        _GOOGLE + "userinfo.profile",
    }
)
_READ = frozenset({"read", "readonly"})
_MORE = ("write", "delete", "admin", "manage", "modify", "send")
# Scopes that only read, though their names don't say so by the rule below. From the scopes each
# server published on 2026-12-25 and its vendor's own list of what they allow:
# developers.google.com/workspace/calendar/api/auth, docs.slack.dev/reference/scopes and
# Atlassian's scopes for Confluence.
KNOWN_READS = frozenset(
    {
        _GOOGLE + "calendar.events.freebusy",
        _GOOGLE + "calendar.freebusy",
        "channels:history",
        "groups:history",
        "im:history",
        "mpim:history",
        "search:read.files",
        "search:read.im",
        "search:read.mpim",
        "search:read.private",
        "search:read.public",
        "search:read.users",
        "search:confluence",
    }
)


def reads_only(scope: str) -> bool:
    """Whether `scope` plainly only reads: `read` or `readonly` is its first part or its last
    (`read:jira-work`, `files:read`, `…/auth/gmail.readonly`), and it names
    nothing that changes things."""
    if scope in KNOWN_READS:
        return True
    name = scope.lower()
    parts = re.split(r"[:./]", name)
    return (parts[0] in _READ or parts[-1] in _READ) and not any(word in name for word in _MORE)


def beyond_reading(scopes: tuple[str, ...]) -> bool:
    """Whether any of `scopes` lets qbot do more than read."""
    return any(scope not in SIGN_IN_SCOPES and not reads_only(scope) for scope in scopes)


@dataclass(frozen=True)
class Choice:
    """What the Owner may let qbot sign in with; `read_only` is None where the server offers no
    scope that only reads, or nothing more than reading."""

    read_only: tuple[str, ...] | None
    full: tuple[str, ...]


def choice(offered: tuple[str, ...]) -> Choice:
    read_only = tuple(s for s in offered if s in SIGN_IN_SCOPES or reads_only(s))
    offers = any(reads_only(s) for s in offered) and beyond_reading(offered)
    return Choice(read_only=read_only if offers else None, full=offered)


def access_given(chosen: Access, *, asked: tuple[str, ...], granted: tuple[str, ...]) -> Access:
    """What a sign-in came to. Full access that came back with nothing beyond reading (the Owner
    unticked the rest at the consent page) is read-only: signing in again can give more. Not where
    the server offers no such choice, or names nothing that reads: the tools would wait for a
    sign-in that never gives more."""
    offered = choice(asked).read_only is not None
    if offered and any(reads_only(s) for s in granted) and not beyond_reading(granted):
        return "read-only"
    return chosen
