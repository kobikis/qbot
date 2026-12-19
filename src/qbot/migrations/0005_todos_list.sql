-- The Owner's to-dos (qbot#13). `number` is how chat names one (#3), never reused. `words` is the
-- text as it is compared for duplicates (qbot.todos.store.normalised). Days are YYYY-MM-DD in the
-- Owner's time zone; times are UTC ISO (qbot.deps.timestamp). A deleted to-do is gone, and a done
-- one is forgotten 7 days after it was done.
CREATE TABLE todos (
    number INTEGER PRIMARY KEY AUTOINCREMENT,
    id TEXT NOT NULL UNIQUE,
    text TEXT NOT NULL CHECK (length(text) BETWEEN 1 AND 200),
    words TEXT NOT NULL,
    due TEXT,
    source TEXT NOT NULL CHECK (source IN ('owner', 'qbot')),
    surface TEXT CHECK (surface IN ('web', 'slack', 'telegram')),
    task_id TEXT,
    status TEXT NOT NULL CHECK (status IN ('open', 'done')),
    created_at TEXT NOT NULL,
    snoozed_until TEXT,
    done_at TEXT
);

CREATE INDEX todos_by_words ON todos (status, words);
