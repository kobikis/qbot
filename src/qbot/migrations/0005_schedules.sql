-- Schedules (qbot#18): Tasks the Owner set to run once or on a repeating rule, and the values
-- their runs track. A Schedule is known by its number, which is never used twice.
CREATE TABLE schedules (
    number INTEGER PRIMARY KEY AUTOINCREMENT,
    text TEXT NOT NULL,
    rule TEXT NOT NULL,             -- JSON, qbot.schedules.rules.rule_json
    time_zone TEXT NOT NULL,        -- IANA, the Owner's when it was made
    skip_if TEXT,                   -- JSON, or NULL for none
    status TEXT NOT NULL CHECK (status IN ('waiting', 'active', 'paused', 'finished')),
    made_in TEXT NOT NULL CHECK (made_in IN ('page', 'chat')),
    thread TEXT,                    -- where its runs answer on Slack or Telegram (#20, #21)
    created_at TEXT NOT NULL,
    next_run_at TEXT,               -- set while active
    last_run TEXT                   -- JSON {at, outcome, taskId?, late?, reason?}
);

-- Each run that started a Task: which Schedule, and the day it ran in the Schedule's time zone.
CREATE TABLE schedule_runs (
    task_id TEXT PRIMARY KEY,
    schedule INTEGER NOT NULL,
    at TEXT NOT NULL,
    day TEXT NOT NULL,
    late INTEGER NOT NULL DEFAULT 0
);

CREATE INDEX schedule_runs_by_schedule ON schedule_runs (schedule);

-- A number a Schedule follows over time; series come in the order they were first tracked.
CREATE TABLE tracked_series (
    schedule INTEGER NOT NULL REFERENCES schedules (number) ON DELETE CASCADE,
    name TEXT NOT NULL,
    unit TEXT,
    PRIMARY KEY (schedule, name)
);

-- One value a day per series; a second run that day replaces it.
CREATE TABLE tracked_points (
    schedule INTEGER NOT NULL,
    name TEXT NOT NULL,
    day TEXT NOT NULL,
    value REAL NOT NULL,
    task_id TEXT NOT NULL,
    PRIMARY KEY (schedule, name, day),
    FOREIGN KEY (schedule, name) REFERENCES tracked_series (schedule, name) ON DELETE CASCADE
);
