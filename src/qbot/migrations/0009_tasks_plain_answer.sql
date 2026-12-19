-- A Task whose answer qbot wrote itself, with no model (a Watch's notice, qbot#19): plain text,
-- never read as Markdown, since it may quote someone's mail subject.
ALTER TABLE tasks ADD COLUMN plain_answer INTEGER NOT NULL DEFAULT 0;
