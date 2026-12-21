-- A Proposal kind may let the Owner edit one text field of the call before approving, and offer
-- a second approve button (qbot#55, `qbot.gateway.tools.Editable`). `arguments` stay the agent's,
-- so the gateway matches the call the agent makes; what runs is them with `owner_text` in
-- `edit_field`. `choice` is the approve button the Owner pressed: the kind's `approve_label`
-- ('approve') or its `second_label` ('second').
ALTER TABLE proposals ADD COLUMN second_label TEXT;
ALTER TABLE proposals ADD COLUMN edit_field TEXT;
ALTER TABLE proposals ADD COLUMN edit_label TEXT;
ALTER TABLE proposals ADD COLUMN edit_max INTEGER;
ALTER TABLE proposals ADD COLUMN choice TEXT CHECK (choice IN ('approve', 'second'));
ALTER TABLE proposals ADD COLUMN owner_text TEXT;
