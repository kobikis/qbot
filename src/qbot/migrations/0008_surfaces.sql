-- Surfaces other than the web (Slack #20, Telegram #21): who the Owner is on each, where each Task
-- asked there answers, which Conversation a message there continues, and what has been sent.
-- `surface` is 'slack' or 'telegram'; `place` and `message` are the Surface's own words for a
-- place (a Slack channel and thread) and a sent message.

-- The one person a Surface answers: their id there, claimed with a one-time code.
CREATE TABLE surface_owners (
    surface TEXT PRIMARY KEY,
    owner_id TEXT NOT NULL,
    claimed_at TEXT NOT NULL
);

-- Where a Task answers on a Surface; `answered` once its answer has been sent, as `answer`.
CREATE TABLE surface_tasks (
    task_id TEXT PRIMARY KEY,
    surface TEXT NOT NULL,
    place TEXT NOT NULL,
    created_at TEXT NOT NULL,
    answered INTEGER NOT NULL DEFAULT 0 CHECK (answered IN (0, 1)),
    answer TEXT
);

CREATE INDEX surface_tasks_open ON surface_tasks (surface, answered);

-- A Surface's thread (or message) and the Conversation that a message in it continues.
CREATE TABLE surface_threads (
    surface TEXT NOT NULL,
    key TEXT NOT NULL,
    conversation_id TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (surface, key)
);

-- What a Surface has sent for a Proposal or a Skill offer, and the status it showed then, so
-- nothing is sent twice and a decision made elsewhere changes the message.
CREATE TABLE surface_messages (
    surface TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('proposal', 'offer')),
    ref TEXT NOT NULL,
    place TEXT NOT NULL,
    message TEXT NOT NULL,
    shown TEXT NOT NULL,
    sent_at TEXT NOT NULL,
    PRIMARY KEY (surface, kind, ref)
);
