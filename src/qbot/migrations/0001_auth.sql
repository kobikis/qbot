-- The Owner's login: one Owner, their passkeys, their sessions (qbot#3).

-- Exactly one row once the Owner has registered. The recovery code is kept only as a hash.
CREATE TABLE owner (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    user_handle BLOB NOT NULL,
    recovery_code_hash TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE passkeys (
    credential_id BLOB PRIMARY KEY,
    public_key BLOB NOT NULL,
    sign_count INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    last_used_at TEXT
);

-- A session cookie's token is kept only as a hash.
CREATE TABLE sessions (
    token_hash TEXT PRIMARY KEY,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL
);
