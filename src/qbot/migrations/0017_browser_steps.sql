-- The Browser's page actions (qbot#60, ADR-0007): each open, read, click, fill or select that
-- reached a Task's browser, so a Task takes at most 30, across its runs and a restart of the app.
-- A Task's rows go when it ends.
CREATE TABLE browser_steps (
    task_id TEXT NOT NULL,
    step INTEGER NOT NULL,
    tool TEXT NOT NULL,
    at TEXT NOT NULL,
    PRIMARY KEY (task_id, step)
);
