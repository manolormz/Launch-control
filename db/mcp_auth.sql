-- MCP operator identity and project/operation grants.
-- Apply only through the normal reviewed schema migration path.
CREATE TABLE IF NOT EXISTS launch_control.mcp_operators (
    operator_id text PRIMARY KEY,
    token_hash text NOT NULL UNIQUE CHECK (token_hash ~ '^[0-9a-f]{64}$'),
    active boolean NOT NULL DEFAULT true,
    created_at timestamptz NOT NULL DEFAULT now(),
    revoked_at timestamptz
);

CREATE TABLE IF NOT EXISTS launch_control.mcp_grants (
    operator_id text NOT NULL REFERENCES launch_control.mcp_operators(operator_id),
    project text NOT NULL,
    operation text NOT NULL,
    active boolean NOT NULL DEFAULT true,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (operator_id, project, operation)
);

CREATE INDEX IF NOT EXISTS mcp_grants_active_lookup
    ON launch_control.mcp_grants (operator_id, operation, project) WHERE active;

COMMENT ON TABLE launch_control.mcp_operators IS
    'MCP identities; token_hash stores SHA-256 digest only, never bearer tokens.';
