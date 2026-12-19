-- Watches (qbot#19): rules the Owner approved that check a source with no model, every 30
-- minutes, and tell the Owner or start a Task when something new appears. Known by a number that
-- is never used twice.
CREATE TABLE watches (
    number INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    source TEXT NOT NULL,               -- JSON: {kind: mail, query} | {kind: github, reason, repo} | {kind: calendar, words}
    instruction TEXT,                   -- what a Task is asked; NULL: tell the Owner
    status TEXT NOT NULL CHECK (status IN ('waiting', 'active', 'paused')),
    made_in TEXT NOT NULL CHECK (made_in IN ('web', 'slack', 'telegram')),
    thread TEXT,                        -- "<surface>:<place>": where its firings answer
    created_at TEXT NOT NULL,
    baseline_pending INTEGER NOT NULL DEFAULT 1, -- its next check only records what's there
    next_check_at TEXT,                 -- set while active
    last_checked_at TEXT,               -- its latest check that worked
    last_fired TEXT,                    -- JSON {at, title, taskId}; the title is untrusted text
    last_error TEXT,                    -- JSON {at, reason}
    failures INTEGER NOT NULL DEFAULT 0, -- failed checks in a row
    paused_because TEXT,                -- why it paused itself
    fired_day TEXT,                     -- the Owner's day of its latest firing
    fired_count INTEGER NOT NULL DEFAULT 0,
    throttled INTEGER NOT NULL DEFAULT 0 -- said it's quiet until tomorrow
);

-- What a watch's checks have seen, so each item fires once (the newest 500 a watch).
CREATE TABLE watch_seen (
    watch INTEGER NOT NULL REFERENCES watches (number) ON DELETE CASCADE,
    key TEXT NOT NULL,
    seen_at INTEGER NOT NULL,           -- an order: larger is newer
    PRIMARY KEY (watch, key)
);

-- Each Task a watch started: a notice it told, or an instruction it asked.
CREATE TABLE watch_firings (
    task_id TEXT PRIMARY KEY,
    watch INTEGER NOT NULL,
    at TEXT NOT NULL
);

CREATE INDEX watch_firings_by_watch ON watch_firings (watch);
