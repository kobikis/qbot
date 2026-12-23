-- Whether the Owner said a connection's answers are public data (qbot#82, ADR-0004 amendment):
-- then its tools aren't private reads, and calling them closes nothing.
ALTER TABLE mcp_connections ADD COLUMN public_answers INTEGER NOT NULL DEFAULT 0
    CHECK (public_answers IN (0, 1));
