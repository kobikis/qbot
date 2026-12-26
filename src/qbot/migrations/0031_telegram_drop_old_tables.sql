-- What Telegram was sent is in `surface_tasks` and `surface_messages` since 0029 (qbot#152), which
-- copied these rows there (qbot#154).
DROP TABLE telegram_tasks;
DROP TABLE telegram_posts;
