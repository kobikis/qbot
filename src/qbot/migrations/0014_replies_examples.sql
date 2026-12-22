-- What the Owner changed in qbot's Replies before Send (qbot#61, `qbot.replies.examples`): qbot's
-- draft and what was sent, the last 20, which the agent reads only through `reply_examples`.
-- One per Proposal, so a Send that runs twice keeps one.
CREATE TABLE reply_examples (
    id TEXT PRIMARY KEY,
    proposal_id TEXT NOT NULL UNIQUE,
    task_id TEXT NOT NULL,
    recipient TEXT NOT NULL,
    subject TEXT NOT NULL,
    draft TEXT NOT NULL,
    sent TEXT NOT NULL,
    kept_at TEXT NOT NULL
);
CREATE INDEX reply_examples_newest ON reply_examples (kept_at DESC);
