-- Conversations (qbot#7): Tasks that follow on from each other. A Conversation's id is its
-- deepagents thread (agent_checkpoints.thread_id), so each Task sees the earlier turns.
-- New tables only: the tasks table is left as it was.
CREATE TABLE conversations (
    id TEXT PRIMARY KEY,
    -- Its first message, on one line, cut short: how the Chat page lists it.
    title TEXT NOT NULL,
    started_at TEXT NOT NULL,
    -- When the Owner last wrote in it, for "Past conversations", latest first.
    active_at TEXT NOT NULL,
    -- Whether any of its Tasks read something private (ADR-0004): the next Task starts so.
    read_private INTEGER NOT NULL DEFAULT 0 CHECK (read_private IN (0, 1))
);

CREATE INDEX conversations_by_activity ON conversations (active_at);

-- Which Conversation each Task belongs to, in the order they were sent. A queued message has
-- its Task's id here before the Task starts.
CREATE TABLE conversation_tasks (
    task_id TEXT PRIMARY KEY,
    conversation_id TEXT NOT NULL REFERENCES conversations (id) ON DELETE CASCADE
);

CREATE INDEX conversation_tasks_by_conversation ON conversation_tasks (conversation_id);

-- Messages waiting for the Task before them in their Conversation to end. Each becomes a Task,
-- with the same id, oldest first.
CREATE TABLE queued_tasks (
    id TEXT PRIMARY KEY REFERENCES conversation_tasks (task_id) ON DELETE CASCADE,
    text TEXT NOT NULL,
    queued_at TEXT NOT NULL
);
