-- What an OAuth connection's sign-in lets qbot do (qbot#98, ADR-0004 amendment).
-- 'read-only': the Owner let qbot sign in to read only, so the tools that change things are off
-- whatever their switch says; NULL: signed in before qbot kept this, or never (nothing is off).
ALTER TABLE mcp_connections ADD COLUMN access TEXT CHECK (access IN ('read-only', 'full'));
-- The scopes the authorization server granted at the last sign-in (a JSON list); NULL: not known.
ALTER TABLE mcp_connections ADD COLUMN granted_scopes TEXT;
