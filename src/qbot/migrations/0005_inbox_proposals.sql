-- The Inbox (qbot#8): what qbot proposes, waiting for the Owner's Approve or Reject. A Proposal is
-- one tool call the agent paused before (deepagents' interrupt_on, ADR-0003); `arguments` are the
-- call's, checked against the tool's strict input and kept as canonical JSON, so the gateway can
-- match the call it later runs. Rows the app refused before the Owner saw them (`refused`) only
-- carry the words the model gets back; the Inbox doesn't list them.
CREATE TABLE proposals (
    id TEXT PRIMARY KEY,
    task_id TEXT NOT NULL REFERENCES tasks (id),
    thread_id TEXT NOT NULL,
    -- One pause of the Task's run; it resumes once none of its rows is waiting.
    pause_id TEXT NOT NULL,
    interrupt_id TEXT NOT NULL,
    position INTEGER NOT NULL,
    tool TEXT NOT NULL,
    kind TEXT NOT NULL,
    kind_label TEXT NOT NULL,
    title TEXT NOT NULL,
    detail TEXT NOT NULL,
    arguments TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('waiting', 'approved', 'rejected', 'refused')),
    refusal TEXT,
    created_at TEXT NOT NULL,
    decided_at TEXT,
    -- When the gateway ran the approved call: it runs once.
    ran_at TEXT
);

CREATE INDEX proposals_by_status ON proposals (status, created_at);
CREATE INDEX proposals_by_pause ON proposals (pause_id, interrupt_id, position);
CREATE INDEX proposals_by_thread ON proposals (thread_id, tool, status);

-- A Task paused for the Owner keeps status 'working' (it hasn't ended) with the time it paused.
ALTER TABLE tasks ADD COLUMN paused_at TEXT;
