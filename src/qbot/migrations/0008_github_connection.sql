-- Settings → GitHub (qbot#17): what qbot's check of the Owner's GitHub token found when it was
-- connected, none of it secret. The tokens themselves are only in the Keychain (`github-token`,
-- `github-notifications-token`). One row while GitHub is connected.
CREATE TABLE github_connection (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    -- The check's findings, as JSON: login, repos, permissions read, the repo checked on.
    found TEXT NOT NULL,
    connected_at TEXT NOT NULL,
    -- GitHub refused the token in a Task since it was connected.
    refused_at TEXT,
    -- The notifications token was checked and kept; GitHub refused it since.
    notifications_at TEXT,
    notifications_refused_at TEXT
);
