-- Import from software-factory (qbot#22): what the one-time import brought in, by the kind and
-- id it had in software-factory, so running it again imports nothing twice. `target` is what it
-- became in qbot (a Note's id, a Schedule's number…), for the record.
CREATE TABLE imported (
    kind TEXT NOT NULL,
    source_id TEXT NOT NULL,
    target TEXT NOT NULL,
    imported_at TEXT NOT NULL,
    PRIMARY KEY (kind, source_id)
);
