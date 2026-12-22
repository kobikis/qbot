-- Each Browser call by its tool-call id (qbot#63, ADR-0007), with what it answered, so a resumed
-- Task that re-runs the step under way gets that answer back and nothing is clicked twice.
-- `answer` is NULL while the call is under way; `refused` says the answer was a refusal's words.
-- A Task's rows go when it ends.
CREATE TABLE browser_calls (
    task_id TEXT NOT NULL,
    call_id TEXT NOT NULL,
    tool TEXT NOT NULL,
    arguments TEXT NOT NULL,
    answer TEXT,
    refused INTEGER NOT NULL DEFAULT 0 CHECK (refused IN (0, 1)),
    at TEXT NOT NULL,
    PRIMARY KEY (task_id, call_id)
);
