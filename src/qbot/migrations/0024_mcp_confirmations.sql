-- An MCP server may ask a person to confirm a call before it makes it (MCP form elicitation,
-- ADR-0004 amendment qbot#121): Gmail does before mail goes to anyone else. Each row is one such
-- question, for one call of one Task (`qbot.mcp.confirmations`). `options` is a JSON list of
-- [value, label]; `request_state` is the server's own, sent back as it came. `status` is
-- 'waiting', 'sending' (the Owner's choice is on its way) or 'done' (`result` is what the model
-- was told). `done_line` and `failed_line`, when set, are the lines under the answer.
CREATE TABLE mcp_confirmations (
    id TEXT PRIMARY KEY,
    task_id TEXT NOT NULL,
    connection TEXT NOT NULL,
    server_id TEXT NOT NULL,
    tool TEXT NOT NULL,
    pinned_version TEXT NOT NULL,
    arguments TEXT NOT NULL,
    request_key TEXT NOT NULL,
    field TEXT NOT NULL,
    message TEXT NOT NULL,
    options TEXT NOT NULL,
    request_state TEXT,
    status TEXT NOT NULL DEFAULT 'waiting',
    result TEXT,
    result_line TEXT,
    done_line TEXT,
    failed_line TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX mcp_confirmations_task ON mcp_confirmations (task_id);

-- A Question answered only with one of its `choices`, never in the Owner's own words
-- (`qbot.gateway.tools.ProposalKind.choices_only`): what an MCP server asks to confirm.
ALTER TABLE proposals ADD COLUMN choices_only INTEGER NOT NULL DEFAULT 0;
