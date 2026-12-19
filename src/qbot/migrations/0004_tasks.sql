-- Tasks: one request to qbot and its answer (qbot#4). Steps and the Plan are what the agent
-- reported, capped (qbot.tasks.events); lines are the app's own, under the answer.
CREATE TABLE tasks (
    id TEXT PRIMARY KEY,
    text TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('working', 'done', 'failed')),
    started_at TEXT NOT NULL,
    ended_at TEXT,
    answer TEXT,
    failure TEXT,
    step_count INTEGER NOT NULL DEFAULT 0,
    steps TEXT NOT NULL DEFAULT '[]',
    plan TEXT NOT NULL DEFAULT '[]',
    lines TEXT NOT NULL DEFAULT '[]'
);

CREATE INDEX tasks_by_start ON tasks (started_at);
