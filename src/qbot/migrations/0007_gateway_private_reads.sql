-- What each Task has read that is private (ADR-0004, qbot#14), as the gateway saw it: so the
-- closing of other operators' outbound tools lasts for the whole Task, across its runs (a resume,
-- a run after the Owner's decision) and a restart of the app.
-- `source` is who holds what was read: '' for the Owner's own data (Notes, Lists, Memory), else
-- the operator of the connection that answered (an MCP read marked private).
CREATE TABLE task_private_reads (
    task_id TEXT NOT NULL,
    source TEXT NOT NULL,
    PRIMARY KEY (task_id, source)
) WITHOUT ROWID;
