"""MCP connections in the app's database (migration `0008_mcp_connections.sql`). Plain functions
on a connection in a transaction; `qbot.mcp.service` decides what to write.

A tool's **review state** compares what the server lists now (`listed`) with what the Owner last
reviewed (`pinned`):
- `None`: the same, so qbot may use it (at its switch);
- `"new"`: never reviewed (the server added it after the first listing);
- `"changed"`: the server lists it differently from what the Owner reviewed;
- `"gone"`: the server no longer lists it.
A tool qbot may not use until the Owner reviews it is never offered to the agent.

While a connection's sign-in is read-only (`access`, qbot#98), a tool that needs more
(`needs_more`) is Off, whatever the Owner had chosen; their choice (`chosen`) is back once they
sign in with full access.
"""

import json
import sqlite3
from dataclasses import dataclass
from typing import Literal, cast

from qbot.mcp.definitions import Definition, Kind, Switch, from_json, stored
from qbot.mcp.scopes import Access

type Review = Literal["new", "changed", "gone"]
type SignIn = Literal["none", "header-token", "oauth"]


@dataclass(frozen=True)
class Tool:
    connection: str
    name: str
    # The Owner's switch, kept while `switch` says Off because the sign-in is read-only.
    chosen: Switch
    label: Kind | None
    listed: Definition | None
    pinned: Definition | None
    read_only_access: bool = False

    @property
    def needs_more(self) -> bool:
        """It changes things, as far as the server and the Owner say, and the sign-in only
        reads. One that either calls a read is worth a try: the server has the last word."""
        return self.read_only_access and self.kind == "action" and self.shown.kind == "action"

    @property
    def switch(self) -> Switch:
        return "off" if self.needs_more else self.chosen

    @property
    def review(self) -> Review | None:
        if self.listed is None:
            return "gone"
        if self.pinned is None:
            return "new"
        if stored(self.pinned) != stored(self.listed):
            return "changed"
        return None

    @property
    def usable(self) -> Definition | None:
        """The definition qbot may use the tool by now, the one the Owner reviewed; None when it
        is Off, waits for the Owner's review or is gone. The one rule for it: whether the model
        can be offered it, and whether its connection is signed in, are separate questions."""
        return self.pinned if self.switch != "off" and self.review is None else None

    @property
    def shown(self) -> Definition:
        """The definition the card shows: as listed, or as pinned once it's gone."""
        found = self.listed or self.pinned
        if found is None:  # take_listing never keeps a row with neither.
            raise ValueError(f"{self.name} has no definition.")
        return found

    @property
    def kind(self) -> Kind:
        return self.label if self.label is not None else self.shown.kind


@dataclass(frozen=True)
class Connection:
    name: str
    server_id: str
    url: str
    sign_in: SignIn
    header: str | None
    may_receive_reads: bool
    # The Owner said its answers are public data: its tools aren't private reads (qbot#82).
    public_answers: bool
    listed_at: str | None
    problem: str | None
    oauth_issuer: str | None
    signed_in_at: str | None
    sign_in_problem: str | None
    # What its sign-in lets qbot do, and the scopes granted; None: not known, or never signed in.
    access: Access | None
    granted_scopes: tuple[str, ...] | None
    added_at: str
    tools: tuple[Tool, ...]

    @property
    def signed_in(self) -> bool:
        return self.sign_in != "oauth" or self.signed_in_at is not None

    def tool(self, name: str) -> Tool | None:
        return next((t for t in self.tools if t.name == name), None)


def _tool(row: sqlite3.Row, access: Access | None) -> Tool:
    return Tool(
        connection=row["connection"],
        name=row["name"],
        chosen=cast(Switch, row["switch"]),
        label=cast(Kind | None, row["kind"]),
        listed=None if row["listed"] is None else from_json(row["listed"]),
        pinned=None if row["pinned"] is None else from_json(row["pinned"]),
        read_only_access=access == "read-only",
    )


def connections(db: sqlite3.Connection) -> list[Connection]:
    """Every connection, in the order the Owner added them, with its tools in the server's."""
    tools: dict[str, list[sqlite3.Row]] = {}
    for row in db.execute("SELECT * FROM mcp_tools ORDER BY connection, position, name"):
        tools.setdefault(row["connection"], []).append(row)
    return [
        Connection(
            name=row["name"],
            server_id=row["server_id"],
            url=row["url"],
            sign_in=cast(SignIn, row["sign_in"]),
            header=row["header"],
            may_receive_reads=bool(row["may_receive_reads"]),
            public_answers=bool(row["public_answers"]),
            listed_at=row["listed_at"],
            problem=row["problem"],
            oauth_issuer=row["oauth_issuer"],
            signed_in_at=row["signed_in_at"],
            sign_in_problem=row["sign_in_problem"],
            access=row["access"],
            granted_scopes=None
            if row["granted_scopes"] is None
            else tuple(json.loads(row["granted_scopes"])),
            added_at=row["added_at"],
            tools=tuple(_tool(tool, row["access"]) for tool in tools.get(row["name"], [])),
        )
        for row in db.execute("SELECT * FROM mcp_connections ORDER BY added_at, rowid")
    ]


def find(db: sqlite3.Connection, name: str) -> Connection | None:
    return next((c for c in connections(db) if c.name == name), None)


def add(
    db: sqlite3.Connection,
    *,
    name: str,
    server_id: str,
    url: str,
    sign_in: SignIn,
    header: str | None,
    now: str,
) -> None:
    db.execute(
        "INSERT INTO mcp_connections (name, server_id, url, sign_in, header, added_at) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (name, server_id, url, sign_in, header, now),
    )


@dataclass(frozen=True)
class ImportedTool:
    name: str
    switch: Switch
    listed: Definition
    pinned: Definition | None


def import_connection(
    db: sqlite3.Connection,
    *,
    name: str,
    server_id: str,
    url: str,
    sign_in: SignIn,
    header: str | None,
    may_receive_reads: bool,
    oauth_issuer: str | None,
    tools: list[ImportedTool],
    now: str,
) -> None:
    """A connection brought in from software-factory (qbot#22) with the Owner's switches and the
    definitions they reviewed there, but no secret and never listed here: qbot doesn't use it
    until the Owner pastes its token or signs in, and the first listing shows what changed."""
    db.execute(
        "INSERT INTO mcp_connections (name, server_id, url, sign_in, header, may_receive_reads, "
        "oauth_issuer, added_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (name, server_id, url, sign_in, header, int(may_receive_reads), oauth_issuer, now),
    )
    db.executemany(
        "INSERT INTO mcp_tools (connection, name, switch, listed, pinned, position) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        [
            (
                name,
                tool.name,
                tool.switch,
                stored(tool.listed),
                None if tool.pinned is None else stored(tool.pinned),
                position,
            )
            for position, tool in enumerate(tools)
        ],
    )


def remove(db: sqlite3.Connection, name: str) -> bool:
    return db.execute("DELETE FROM mcp_connections WHERE name = ?", (name,)).rowcount > 0


def set_problem(db: sqlite3.Connection, name: str, problem: str | None) -> None:
    db.execute("UPDATE mcp_connections SET problem = ? WHERE name = ?", (problem, name))


def set_may_receive_reads(db: sqlite3.Connection, name: str, allowed: bool) -> None:
    db.execute(
        "UPDATE mcp_connections SET may_receive_reads = ? WHERE name = ?", (int(allowed), name)
    )


def set_public_answers(db: sqlite3.Connection, name: str, public: bool) -> None:
    db.execute("UPDATE mcp_connections SET public_answers = ? WHERE name = ?", (int(public), name))


def signed_in(
    db: sqlite3.Connection,
    name: str,
    *,
    issuer: str,
    access: Access,
    granted: tuple[str, ...],
    now: str,
) -> None:
    db.execute(
        "UPDATE mcp_connections SET oauth_issuer = ?, signed_in_at = ?, access = ?, "
        "granted_scopes = ?, sign_in_problem = NULL, problem = NULL WHERE name = ?",
        (issuer, now, access, json.dumps(granted), name),
    )


def signed_out(db: sqlite3.Connection, name: str, problem: str) -> None:
    """The sign-in no longer works (its refresh token was refused): the Owner connects again."""
    db.execute(
        "UPDATE mcp_connections SET signed_in_at = NULL, problem = ? WHERE name = ?",
        (problem, name),
    )


def sign_in_failed(db: sqlite3.Connection, name: str, problem: str) -> None:
    db.execute("UPDATE mcp_connections SET sign_in_problem = ? WHERE name = ?", (problem, name))


def take_listing(
    db: sqlite3.Connection, connection: Connection, listed: list[Definition], *, now: str
) -> None:
    """The tools as the server listed them now. On the connection's first listing every tool
    starts at Ask, reviewed (the Owner sees the list as they add it); later, a tool the server
    adds starts at Ask but waits for the Owner's review. A tool it no longer lists keeps its row
    (shown gone) if the Owner had reviewed it, else is forgotten."""
    first = connection.listed_at is None
    names = {definition.name for definition in listed}
    for position, definition in enumerate(listed):
        text = stored(definition)
        db.execute(
            "INSERT INTO mcp_tools (connection, name, switch, listed, pinned, position) "
            "VALUES (?, ?, 'ask', ?, ?, ?) ON CONFLICT (connection, name) DO UPDATE SET "
            "listed = excluded.listed, position = excluded.position",
            (connection.name, definition.name, text, text if first else None, position),
        )
    for tool in connection.tools:
        if tool.name in names:
            continue
        if tool.pinned is None:
            db.execute(
                "DELETE FROM mcp_tools WHERE connection = ? AND name = ?",
                (connection.name, tool.name),
            )
        else:
            db.execute(
                "UPDATE mcp_tools SET listed = NULL WHERE connection = ? AND name = ?",
                (connection.name, tool.name),
            )
    db.execute(
        "UPDATE mcp_connections SET listed_at = ?, problem = NULL WHERE name = ?",
        (now, connection.name),
    )


def seen_now(db: sqlite3.Connection, connection: str, definition: Definition) -> None:
    """A call found the tool listed as `definition`: the card shows it (changed, if it is)."""
    db.execute(
        "UPDATE mcp_tools SET listed = ? WHERE connection = ? AND name = ?",
        (stored(definition), connection, definition.name),
    )


def gone_now(db: sqlite3.Connection, connection: str, tool: str) -> None:
    db.execute(
        "UPDATE mcp_tools SET listed = NULL WHERE connection = ? AND name = ?", (connection, tool)
    )


def set_tool(
    db: sqlite3.Connection,
    connection: str,
    tool: str,
    *,
    switch: Switch | None = None,
    label: Kind | None = None,
    clear_label: bool = False,
    pin: Definition | None = None,
) -> None:
    if switch is not None:
        db.execute(
            "UPDATE mcp_tools SET switch = ? WHERE connection = ? AND name = ?",
            (switch, connection, tool),
        )
    if label is not None or clear_label:
        db.execute(
            "UPDATE mcp_tools SET kind = ? WHERE connection = ? AND name = ?",
            (label, connection, tool),
        )
    if pin is not None:
        db.execute(
            "UPDATE mcp_tools SET pinned = ? WHERE connection = ? AND name = ?",
            (stored(pin), connection, tool),
        )


def forget_tool(db: sqlite3.Connection, connection: str, tool: str) -> None:
    db.execute("DELETE FROM mcp_tools WHERE connection = ? AND name = ?", (connection, tool))
