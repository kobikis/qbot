-- The Slack messages qbot's app has taken (qbot#88): one message is one request, however many
-- times Slack delivers it. Kept a day, by `channel:ts`, which Slack gives each message.
CREATE TABLE slack_seen_messages (
    message TEXT PRIMARY KEY,
    seen_at TEXT NOT NULL
);
