-- Proposals the app makes itself from the Owner's chat words (a Watch, qbot#19), with no Task
-- paused for them. The Inbox lists them beside the agent's (`proposals`); the area named by `kind`
-- takes the Owner's decision (`qbot.inbox.store.AppProposalKind`), keyed by its own `ref`.
CREATE TABLE app_proposals (
    id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    kind_label TEXT NOT NULL,
    approve_label TEXT NOT NULL,
    ref TEXT NOT NULL,
    title TEXT NOT NULL,
    detail TEXT NOT NULL,
    -- A page of the web UI that shows what it is about, and its link's words.
    see_path TEXT,
    see_label TEXT,
    -- `withdrawn`: what it was about is gone (a Watch deleted before it was decided).
    status TEXT NOT NULL CHECK (status IN ('waiting', 'approved', 'rejected', 'withdrawn')),
    created_at TEXT NOT NULL,
    decided_at TEXT
);

CREATE INDEX app_proposals_by_ref ON app_proposals (kind, ref);
