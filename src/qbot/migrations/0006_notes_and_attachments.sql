-- Notes and their Attachments (qbot#9). An Attachment's bytes are a file under the data dir
-- (`attachments/<id>`); this table names it. notes_search is the full-text index over a Note's
-- title, text and Attachments (captions and file names), written by qbot.notes.search: its
-- columns hold qbot's own normalised words, and `variants` the same words without Hebrew prefix
-- letters or English plural endings.
-- `seq` is the rowid, named so VACUUM keeps it: notes_search is keyed on it.
CREATE TABLE notes (
    seq INTEGER PRIMARY KEY,
    id TEXT NOT NULL UNIQUE,
    title TEXT NOT NULL,
    text TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX notes_by_update ON notes (updated_at);

CREATE TABLE note_attachments (
    id TEXT PRIMARY KEY,
    note_id TEXT NOT NULL REFERENCES notes (id) ON DELETE CASCADE,
    position INTEGER NOT NULL,
    name TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('image', 'audio', 'video')),
    mime_type TEXT NOT NULL,
    size INTEGER NOT NULL,
    caption TEXT NOT NULL DEFAULT ''
);

CREATE INDEX note_attachments_by_note ON note_attachments (note_id, position);

-- Its rowid is the Note's `seq`.
CREATE VIRTUAL TABLE notes_search USING fts5 (
    title,
    text,
    files,
    variants,
    tokenize = 'unicode61 remove_diacritics 2'
);
