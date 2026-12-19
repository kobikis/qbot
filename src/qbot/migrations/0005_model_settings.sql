-- Settings → Model (qbot#5): what the next Task runs on. One row; no row means the defaults
-- (Claude Sonnet 5.5, $1 a Task). The API key itself is in the Keychain (anthropic-api-key):
-- only when it was last checked, and whether Claude took it, are kept here.
CREATE TABLE model_settings (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    provider TEXT NOT NULL CHECK (provider IN ('anthropic', 'ollama')),
    claude_model TEXT NOT NULL,
    task_budget_cents INTEGER NOT NULL,
    ollama_url TEXT NOT NULL,
    ollama_model TEXT,
    key_checked_at TEXT,
    key_works INTEGER
);
