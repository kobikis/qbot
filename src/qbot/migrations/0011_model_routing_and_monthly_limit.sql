-- Routine and harder-request Claude models, and a monthly limit (qbot#37). The one Claude model
-- a saved row had becomes its routine model; the rest take the new defaults (Sonnet 5.5 for
-- harder requests, $10 a month). No row still means the defaults.
ALTER TABLE model_settings RENAME COLUMN claude_model TO routine_model;
ALTER TABLE model_settings ADD COLUMN harder_model TEXT NOT NULL DEFAULT 'claude-sonnet-5-5';
ALTER TABLE model_settings ADD COLUMN monthly_limit_cents INTEGER NOT NULL DEFAULT 1000;

-- Where each Task came from, and the Claude model the Owner named for it (a `haiku:` prefix or
-- the Chat page's picker), if any: written when it is asked, queued or not. No row means the
-- Owner, with no model named (a Task from before this).
CREATE TABLE task_origins (
    task_id TEXT PRIMARY KEY,
    origin TEXT NOT NULL CHECK (origin IN ('owner', 'schedule', 'watch')),
    model TEXT
);

-- The Chat page's model picker, as the Owner last left it in each Conversation: a Claude
-- model's id, or NULL for Auto.
ALTER TABLE conversations ADD COLUMN model_choice TEXT;
