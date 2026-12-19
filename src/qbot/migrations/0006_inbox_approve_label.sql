-- The Approve button's word for a Proposal's kind (qbot#11): "Remember" for a Fact.
ALTER TABLE proposals ADD COLUMN approve_label TEXT NOT NULL DEFAULT 'Approve';
