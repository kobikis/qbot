-- Lists (qbot#10): a List is a Note (a `notes` row, its text empty) with a name and items in
-- place of text. `name_key` is the name as Lists are matched (case and spacing aside), once.
-- An item is plain text the Owner ticks (`text`, `done`) or a `key: value` entry; `by` says
-- whether the Owner or the agent added it, and `task_id` which Task, for the agent's.
CREATE TABLE lists (
    note_id TEXT PRIMARY KEY REFERENCES notes (id) ON DELETE CASCADE,
    name_key TEXT NOT NULL UNIQUE
);

CREATE TABLE list_items (
    id TEXT PRIMARY KEY,
    note_id TEXT NOT NULL REFERENCES lists (note_id) ON DELETE CASCADE,
    position INTEGER NOT NULL,
    text TEXT,
    done INTEGER NOT NULL DEFAULT 0 CHECK (done IN (0, 1)),
    key TEXT,
    value TEXT,
    by TEXT NOT NULL CHECK (by IN ('owner', 'agent')),
    task_id TEXT,
    CHECK ((text IS NULL) = (key IS NOT NULL) AND (key IS NULL) = (value IS NULL))
);

CREATE INDEX list_items_by_list ON list_items (note_id, position);
