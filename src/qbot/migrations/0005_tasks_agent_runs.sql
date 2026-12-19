-- How each Task has fared with the agent (qbot#6): how often it was started, how often the agent
-- stopped under it (it resumes once, then fails), and whether it waits in the queue for the agent.
-- A Task waiting here is still 'working' in tasks; its view says "queued".
CREATE TABLE task_agent_runs (
    task_id TEXT PRIMARY KEY REFERENCES tasks (id) ON DELETE CASCADE,
    runs INTEGER NOT NULL DEFAULT 0,
    stops INTEGER NOT NULL DEFAULT 0,
    waiting INTEGER NOT NULL DEFAULT 0 CHECK (waiting IN (0, 1))
);

CREATE INDEX task_agent_runs_waiting ON task_agent_runs (waiting);
