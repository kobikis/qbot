-- MCP connections (qbot#16, ADR-0004): servers the Owner added in Settings → Connections, and
-- each one's tools as the server last listed them and as the Owner last reviewed them. No secret
-- is kept here: a header token, an OAuth client and refresh token live in the Keychain.
CREATE TABLE mcp_connections (
    name TEXT PRIMARY KEY,
    -- Random, fixed for this server: an approved Ask call is bound to it, so a connection
    -- removed and added again under the same name can't run a call approved for the old one.
    server_id TEXT NOT NULL,
    url TEXT NOT NULL,
    sign_in TEXT NOT NULL CHECK (sign_in IN ('none', 'header-token', 'oauth')),
    -- A header token's header, as the Owner named it; NULL: Authorization: Bearer.
    header TEXT,
    -- The Owner said it may receive what qbot has read: its On tools never close.
    may_receive_reads INTEGER NOT NULL DEFAULT 0,
    -- When the tools were last listed; NULL: never (an OAuth connection before its sign-in).
    listed_at TEXT,
    -- Why the last listing or call failed, in words, until one works.
    problem TEXT,
    -- An OAuth connection's sign-in: where, and when (NULL: not signed in).
    oauth_issuer TEXT,
    signed_in_at TEXT,
    -- Why the Owner's last Connect didn't sign in, until one does.
    sign_in_problem TEXT,
    added_at TEXT NOT NULL
);

CREATE TABLE mcp_tools (
    connection TEXT NOT NULL REFERENCES mcp_connections (name) ON DELETE CASCADE,
    name TEXT NOT NULL,
    switch TEXT NOT NULL DEFAULT 'ask' CHECK (switch IN ('off', 'ask', 'on')),
    -- The Owner's label; NULL: the server's (a read only with readOnlyHint).
    kind TEXT CHECK (kind IN ('read', 'action')),
    -- The definition as the server last listed it (canonical JSON); NULL: no longer listed.
    listed TEXT,
    -- The definition as the Owner last reviewed it; NULL: never reviewed. qbot uses a tool only
    -- while the two are the same.
    pinned TEXT,
    position INTEGER NOT NULL,
    PRIMARY KEY (connection, name)
);
