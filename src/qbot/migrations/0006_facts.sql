-- Facts (qbot#11): short facts or standing instructions the Owner writes, given to every Task at
-- the end of its system prompt. Only the Owner adds one (the agent may only propose one, through
-- the Inbox). `position` is the Owner's order, 0 first; a Fact's number is its place + 1.
CREATE TABLE facts (
    id TEXT PRIMARY KEY,
    text TEXT NOT NULL CHECK (length(text) BETWEEN 1 AND 300),
    position INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX facts_by_position ON facts (position);
