-- "Always allow" on a Proposal (ADR-0004 amendment, reads only). `may_always`: the Proposal is a
-- call to a connection's read, so a Surface may offer it. `always`: the Owner approved it that
-- way, and the tool went On.
ALTER TABLE proposals ADD COLUMN may_always INTEGER NOT NULL DEFAULT 0;
ALTER TABLE proposals ADD COLUMN always INTEGER NOT NULL DEFAULT 0;
