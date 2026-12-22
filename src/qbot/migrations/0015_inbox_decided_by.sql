-- Who decided a Proposal (qbot#62): 'owner' (Approve or Reject, on any Surface), or 'app' when a
-- Schedule's next run replaced the run that still waited (qbot#44), rejecting what it proposed.
-- Only the Owner's own Reject keeps qbot from proposing the same Schedule or Watch for 30 days.
-- NULL: decided before this.
ALTER TABLE proposals ADD COLUMN decided_by TEXT CHECK (decided_by IN ('owner', 'app'));
