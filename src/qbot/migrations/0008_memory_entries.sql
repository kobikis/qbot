-- Memory (qbot#12): what qbot remembers of each finished Task, recalled in later Tasks with
-- `recall` and reviewed in Settings → Memory. One entry a Task, written when the Task ends
-- (`qbot.memory.task_end`) unless memory is paused. `content` is a short summary of the answer
-- (or why it failed); `attachments` the names of the files sent with it (JSON), never the files.
-- `external`: the Task read external content (`task_external_reads`); `private`: it read the
-- Owner's private data (`task_private_reads`).
CREATE TABLE memory_entries (
    seq INTEGER PRIMARY KEY,
    task_id TEXT NOT NULL UNIQUE,
    at TEXT NOT NULL,
    request TEXT NOT NULL,
    content TEXT NOT NULL,
    failed INTEGER NOT NULL DEFAULT 0 CHECK (failed IN (0, 1)),
    external INTEGER NOT NULL DEFAULT 0 CHECK (external IN (0, 1)),
    private INTEGER NOT NULL DEFAULT 0 CHECK (private IN (0, 1)),
    attachments TEXT NOT NULL DEFAULT '[]',
    schedule INTEGER,
    conversation_id TEXT
);

CREATE INDEX memory_entries_by_time ON memory_entries (at);

-- Full-text search over the entries, split into words as Notes are (`qbot.notes.search`).
-- Its rowid is the entry's `seq`.
CREATE VIRTUAL TABLE memory_search USING fts5 (
    request,
    content,
    files,
    variants,
    tokenize = 'unicode61 remove_diacritics 2'
);

-- One row while the Owner has paused memory: Tasks are answered and not remembered.
CREATE TABLE memory_paused (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    since TEXT NOT NULL
);
