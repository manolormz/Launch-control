-- SQL integration assertions for PGlite. Runs after schema_base, missions,
-- mcp_auth and mcp_oauth. No production data is read or modified.
BEGIN;
INSERT INTO launch_control.mcp_operators(operator_id, token_hash)
VALUES ('mcp_test_operator', repeat('a', 64));
INSERT INTO launch_control.mcp_grants(operator_id, project, operation)
VALUES ('mcp_test_operator', 'postulador-mx', 'deploy.request');
INSERT INTO launch_control.mcp_oauth_clients(client_id, redirect_uris)
VALUES ('mcp-test-client', '["https://chatgpt.com/connector_platform_oauth_redirect"]'::jsonb);
INSERT INTO launch_control.mcp_oauth_codes(code_hash, client_id, redirect_uri, code_challenge, operator_id, expires_at)
VALUES (repeat('b', 64), 'mcp-test-client', 'https://chatgpt.com/connector_platform_oauth_redirect', repeat('c', 43), 'mcp_test_operator', now() + interval '1 minute');
INSERT INTO launch_control.mcp_oauth_tokens(token_hash, operator_id, client_id, kind, expires_at)
VALUES (repeat('d', 64), 'mcp_test_operator', 'mcp-test-client', 'access', now() + interval '15 minutes');
DO $$ BEGIN
  IF NOT EXISTS (SELECT 1 FROM launch_control.mcp_operators WHERE operator_id='mcp_test_operator' AND token_hash=repeat('a',64) AND active) THEN
    RAISE EXCEPTION 'operator hash lookup failed';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM launch_control.mcp_grants WHERE operator_id='mcp_test_operator' AND active) THEN
    RAISE EXCEPTION 'grant lookup failed';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM launch_control.mcp_oauth_codes WHERE code_hash=repeat('b',64)) THEN
    RAISE EXCEPTION 'OAuth code insert failed';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM launch_control.mcp_oauth_tokens WHERE token_hash=repeat('d',64) AND kind='access') THEN
    RAISE EXCEPTION 'OAuth token insert failed';
  END IF;
END $$;
ROLLBACK;
