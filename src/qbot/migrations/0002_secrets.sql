-- The names of the secrets in the Keychain and when each was saved. Never a value (qbot#3).
CREATE TABLE secrets (
    name TEXT PRIMARY KEY,
    updated_at TEXT NOT NULL
);
