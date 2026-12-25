-- A Question (qbot#116): a Proposal the Owner answers in words instead of approving
-- (`qbot.gateway.tools.ProposalKind.answer_max`). `answer_max` is the most characters the answer
-- may be, NULL for any other Proposal; `choices` the answers the agent suggested, a JSON list.
-- Answered is status 'approved' with the answer in `owner_text`; skipped is 'rejected'.
ALTER TABLE proposals ADD COLUMN answer_max INTEGER;
ALTER TABLE proposals ADD COLUMN choices TEXT;
