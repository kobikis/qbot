-- Deleting a Conversation (qbot.conversations.delete) takes its Tasks, and what they cost with
-- them. This keeps the cost alone, so the monthly limit for Claude still counts it: when each
-- deleted Task started, and dollars.
CREATE TABLE deleted_task_costs (
    started_at TEXT NOT NULL,
    usd REAL NOT NULL
);

CREATE INDEX deleted_task_costs_by_start ON deleted_task_costs (started_at);

-- What is forgotten leaves the search index at once, instead of when SQLite next merges it.
INSERT INTO memory_search (memory_search, rank) VALUES ('secure-delete', 1);
