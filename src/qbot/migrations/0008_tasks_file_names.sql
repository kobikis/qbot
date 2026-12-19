-- The names of the files the Owner sent with a Task's message (qbot#12): the files themselves
-- are kept in memory only while the Task runs (`qbot.tasks.files`). Memory keeps the names.
CREATE TABLE task_file_names (
    task_id TEXT PRIMARY KEY,
    names TEXT NOT NULL
);
