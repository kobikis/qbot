-- Telegram (qbot#21): which Tasks answer in the Owner's Telegram chat, which of the bot's messages
-- is about which Task (a reply to one continues its Conversation, also after a restart), and the
-- Proposals and Skill offers shown there with buttons.
CREATE TABLE telegram_tasks (
    task_id TEXT PRIMARY KEY,
    chat_id INTEGER NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('asked', 'schedule', 'draft')),
    status_message INTEGER,           -- the "working on it" message, edited as the Task works
    asked_at TEXT NOT NULL,
    answered_at TEXT                  -- once its answer (or failure) was sent
);

CREATE TABLE telegram_messages (
    chat_id INTEGER NOT NULL,
    message_id INTEGER NOT NULL,
    task_id TEXT NOT NULL,
    PRIMARY KEY (chat_id, message_id)
);

-- `/new`: the chat's next message starts a fresh Conversation.
CREATE TABLE telegram_chats (
    chat_id INTEGER PRIMARY KEY,
    fresh_next INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE telegram_posts (
    kind TEXT NOT NULL CHECK (kind IN ('proposal', 'offer')),
    ref TEXT NOT NULL,
    chat_id INTEGER NOT NULL,
    message_id INTEGER,
    settled INTEGER NOT NULL DEFAULT 0, -- decided, and its message says so (buttons gone)
    PRIMARY KEY (kind, ref)
);
