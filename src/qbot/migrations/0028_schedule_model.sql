-- The Claude model the Owner picked for a Schedule's runs, on the Schedules page. NULL: the
-- routine model, whatever Settings -> Model says when a run starts. A migration that retires a
-- model moves this too, as 0025 moved the others.
ALTER TABLE schedules ADD COLUMN model TEXT;
