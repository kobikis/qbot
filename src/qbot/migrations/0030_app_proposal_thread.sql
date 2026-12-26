-- Where a Proposal the app opened from the Owner's chat words is shown besides the Inbox
-- (qbot#153): `<surface>:<place>`, a place only the Owner reads. NULL: the Inbox (and Telegram,
-- which shows every waiting Proposal).
ALTER TABLE app_proposals ADD COLUMN thread TEXT;
