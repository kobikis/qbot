-- Tasks that read external content (qbot#10): words that may come from mail, a web page or
-- another outside source, such as a List holding items the agent added. One row a Task, written
-- by the gateway tool that read it (`qbot.tasks.external_reads`). Memory (#12) reads it.
CREATE TABLE task_external_reads (
    task_id TEXT PRIMARY KEY,
    source TEXT NOT NULL,
    at TEXT NOT NULL
);
