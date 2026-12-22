-- Settings → Browser (qbot#57, ADR-0007): one row while the Owner has the Browser on, none while
-- it is off, which it is until they turn it on.
CREATE TABLE browser_enabled (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    since TEXT NOT NULL
);
