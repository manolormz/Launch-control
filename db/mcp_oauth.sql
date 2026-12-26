-- OAuth state and opaque-token hashes. Apply through the reviewed migration path only.
CREATE TABLE IF NOT EXISTS launch_control.mcp_oauth_clients (
 client_id text PRIMARY KEY, redirect_uris jsonb NOT NULL, created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS launch_control.mcp_oauth_codes (
 code_hash text PRIMARY KEY CHECK(code_hash ~ '^[0-9a-f]{64}$'), client_id text NOT NULL REFERENCES launch_control.mcp_oauth_clients,
 redirect_uri text NOT NULL, code_challenge text NOT NULL, operator_id text NOT NULL REFERENCES launch_control.mcp_operators,
 expires_at timestamptz NOT NULL
);
CREATE TABLE IF NOT EXISTS launch_control.mcp_oauth_tokens (
 token_hash text PRIMARY KEY CHECK(token_hash ~ '^[0-9a-f]{64}$'), operator_id text NOT NULL REFERENCES launch_control.mcp_operators,
 client_id text NOT NULL REFERENCES launch_control.mcp_oauth_clients, kind text NOT NULL CHECK(kind IN ('access','refresh')),
 expires_at timestamptz NOT NULL, revoked_at timestamptz
);
