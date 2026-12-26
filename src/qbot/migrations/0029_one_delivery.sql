-- Telegram's record of what it sent moves to the tables Slack uses (qbot#152): `surface_tasks` and
-- `surface_messages`. `telegram_tasks` and `telegram_posts` stay as they were, unused, until
-- qbot#154 drops them. `telegram_messages` and `telegram_chats` are still Telegram's own.

-- Why the Task answers there: the Owner asked, it runs on qbot's own clock, or it drafts a Skill.
-- Slack doesn't tell them apart, so its earlier rows all say 'asked'.
ALTER TABLE surface_tasks ADD COLUMN kind TEXT NOT NULL DEFAULT 'asked'
    CHECK (kind IN ('asked', 'schedule', 'draft'));
ALTER TABLE surface_tasks ADD COLUMN answered_at TEXT;

-- The "working on it" message of a Task asked on Telegram, edited as it works.
CREATE TABLE telegram_status (
    task_id TEXT PRIMARY KEY,
    message_id INTEGER NOT NULL
);

INSERT OR IGNORE INTO surface_tasks
    (task_id, surface, place, created_at, answered, answer, kind, answered_at)
SELECT task_id, 'telegram', CAST(chat_id AS TEXT), asked_at, answered_at IS NOT NULL, NULL, kind,
    answered_at
FROM telegram_tasks ORDER BY rowid;

INSERT INTO telegram_status (task_id, message_id)
SELECT task_id, status_message FROM telegram_tasks
WHERE status_message IS NOT NULL AND answered_at IS NULL;

-- Runs that ended before the upgrade and that Telegram never sent (they were over an hour old
-- when it first saw them) count as sent, or they would all arrive at once.
INSERT OR IGNORE INTO surface_tasks
    (task_id, surface, place, created_at, answered, answer, kind, answered_at)
SELECT r.task_id, 'telegram', substr(s.thread, length('telegram:') + 1), r.at, 1, NULL, 'schedule',
    NULL
FROM schedule_runs r
JOIN schedules s ON s.number = r.schedule
JOIN tasks t ON t.id = r.task_id
WHERE s.thread LIKE 'telegram:%' AND t.status IN ('done', 'failed');

-- `shown` is the status a message shows: a settled one's as it is now, so it isn't edited again;
-- one not settled still shows its buttons.
INSERT OR IGNORE INTO surface_messages (surface, kind, ref, place, message, shown, sent_at)
SELECT 'telegram', o.kind, o.ref, CAST(o.chat_id AS TEXT),
    COALESCE(CAST(o.message_id AS TEXT), ''),
    CASE WHEN o.settled THEN COALESCE(p.status, a.status, f.status, 'waiting') ELSE 'waiting' END,
    COALESCE(p.created_at, a.created_at, f.created_at, '')
FROM telegram_posts o
LEFT JOIN proposals p ON o.kind = 'proposal' AND p.id = o.ref
LEFT JOIN app_proposals a ON o.kind = 'proposal' AND a.id = o.ref
LEFT JOIN skill_offers f ON o.kind = 'offer' AND f.id = o.ref
ORDER BY o.rowid;
