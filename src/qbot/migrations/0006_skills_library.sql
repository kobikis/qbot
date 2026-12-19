-- Skills (qbot#15). A Skill's files are in the data dir's skills folder (`skills/<name>/`); this
-- row fixes it at its content hash (`version`) and holds its on/off switch. Only the Owner adds
-- one: an upload on the Skills page, or an approved proposal (Save as skill).
CREATE TABLE skills (
    name TEXT PRIMARY KEY,
    description TEXT NOT NULL,
    version TEXT NOT NULL,
    enabled INTEGER NOT NULL CHECK (enabled IN (0, 1)),
    origin TEXT NOT NULL CHECK (origin IN ('upload', 'proposal')),
    added_at TEXT NOT NULL
);

-- Which Skills a Task read (through the gateway): a Schedule whose runs use one isn't offered to
-- become one.
CREATE TABLE skill_uses (
    task_id TEXT NOT NULL,
    name TEXT NOT NULL,
    version TEXT NOT NULL,
    at TEXT NOT NULL,
    PRIMARY KEY (task_id, name)
);

-- A Task that drafts a Skill (Save as skill): the Task whose answer it learns from, the request
-- (that Task's text, or its Schedule's), the name the Owner asked for, and the Schedule whose
-- suggestion asked for it, if any.
CREATE TABLE skill_drafts (
    task_id TEXT PRIMARY KEY REFERENCES tasks (id),
    source_task_id TEXT NOT NULL REFERENCES tasks (id),
    request TEXT NOT NULL,
    name TEXT,
    schedule INTEGER
);

-- A question under a Task's answer: a Schedule's suggestion to draft a Skill from its request
-- ('draft', once per Schedule), or, once that Skill is added, the offer to switch the Schedule to
-- it ('switch').
CREATE TABLE skill_offers (
    id TEXT PRIMARY KEY,
    task_id TEXT NOT NULL REFERENCES tasks (id),
    kind TEXT NOT NULL CHECK (kind IN ('draft', 'switch')),
    status TEXT NOT NULL CHECK (status IN ('waiting', 'accepted', 'declined')),
    schedule INTEGER NOT NULL,
    skill TEXT,
    draft_task_id TEXT,
    created_at TEXT NOT NULL,
    decided_at TEXT
);

CREATE INDEX skill_offers_by_task ON skill_offers (task_id);
CREATE INDEX skill_offers_by_schedule ON skill_offers (schedule, kind);
