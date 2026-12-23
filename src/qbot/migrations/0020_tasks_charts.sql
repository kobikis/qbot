-- The charts a Task's model asked qbot to draw under its answer (qbot#84, `qbot.charts`): a JSON
-- list, each with the model's id for the call that made it, so a resumed Task adds none twice.
ALTER TABLE tasks ADD COLUMN charts TEXT NOT NULL DEFAULT '[]';
