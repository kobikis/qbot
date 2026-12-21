-- Where a Schedule's runs answer can now be chosen on the Schedules page (qbot#43). Only the runs
-- that start once it answers there arrive there: `thread_since` is when `thread` was last set.
-- NULL: every run (a Schedule from before this, whose `thread` was set when it was made).
ALTER TABLE schedules ADD COLUMN thread_since TEXT;
