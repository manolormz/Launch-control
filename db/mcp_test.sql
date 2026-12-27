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
INSERT INTO launch_control.mcp_oauth_tokens(token_hash, operator_id, client_id, kind, family_id, expires_at)
VALUES (repeat('d', 64), 'mcp_test_operator', 'mcp-test-client', 'access', 'mcp-test-family', now() + interval '15 minutes');
INSERT INTO launch_control.mcp_oauth_tokens(token_hash, operator_id, client_id, kind, family_id, expires_at)
VALUES (repeat('e', 64), 'mcp_test_operator', 'mcp-test-client', 'refresh', 'mcp-test-family', now() + interval '30 days');
INSERT INTO launch_control.mcp_oauth_csrf(nonce,expires_at) VALUES ('mcp-test-nonce',now()+interval '10 minutes');
DO $$ DECLARE n integer; i integer; BEGIN
  IF NOT EXISTS (SELECT 1 FROM launch_control.mcp_operators WHERE operator_id='mcp_test_operator' AND token_hash=repeat('a',64) AND active) THEN
    RAISE EXCEPTION 'operator hash lookup failed';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM launch_control.mcp_grants WHERE operator_id='mcp_test_operator' AND active) THEN
    RAISE EXCEPTION 'grant lookup failed';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM launch_control.mcp_oauth_codes WHERE code_hash=repeat('b',64)) THEN
    RAISE EXCEPTION 'OAuth code insert failed';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM launch_control.mcp_oauth_tokens WHERE token_hash=repeat('d',64) AND kind='access' AND family_id='mcp-test-family') THEN
    RAISE EXCEPTION 'OAuth token insert failed';
  END IF;
  UPDATE launch_control.mcp_oauth_codes SET consumed_at=now() WHERE code_hash=repeat('b',64) AND consumed_at IS NULL; GET DIAGNOSTICS n = ROW_COUNT;
  IF n <> 1 THEN RAISE EXCEPTION 'authorization code atomic consume failed'; END IF;
  UPDATE launch_control.mcp_oauth_codes SET consumed_at=now() WHERE code_hash=repeat('b',64) AND consumed_at IS NULL; GET DIAGNOSTICS n = ROW_COUNT;
  IF n <> 0 THEN RAISE EXCEPTION 'authorization code reused'; END IF;
  UPDATE launch_control.mcp_oauth_tokens SET revoked_at=now() WHERE token_hash=repeat('e',64);
  UPDATE launch_control.mcp_oauth_tokens SET revoked_at=now() WHERE family_id='mcp-test-family';
  IF EXISTS (SELECT 1 FROM launch_control.mcp_oauth_tokens WHERE family_id='mcp-test-family' AND revoked_at IS NULL) THEN RAISE EXCEPTION 'family revocation failed'; END IF;
  IF NOT EXISTS (SELECT 1 FROM launch_control.mcp_oauth_csrf WHERE nonce='mcp-test-nonce') THEN RAISE EXCEPTION 'CSRF nonce insert failed'; END IF;
  INSERT INTO launch_control.mcp_oauth_csrf(nonce,expires_at) VALUES ('mcp-test-nonce',now()+interval '10 minutes') ON CONFLICT DO NOTHING; GET DIAGNOSTICS n = ROW_COUNT;
  IF n <> 0 THEN RAISE EXCEPTION 'CSRF nonce was reusable'; END IF;
  IF launch_control.mcp_oauth_register('mcp-too-many','[]'::jsonb,1) IS NOT NULL THEN RAISE EXCEPTION 'client maximum was not enforced'; END IF;
  FOR i IN 1..10 LOOP IF NOT launch_control.mcp_oauth_attempt_allowed('mcp-test-ip','mcp-test-client',now()) THEN RAISE EXCEPTION 'attempt limit blocked too early'; END IF; END LOOP;
  IF launch_control.mcp_oauth_attempt_allowed('mcp-test-ip','mcp-test-client',now()) THEN RAISE EXCEPTION 'IP brute-force limit failed'; END IF;
  INSERT INTO launch_control.mcp_oauth_tokens(token_hash,operator_id,client_id,kind,family_id,expires_at) VALUES(repeat('f',64),'mcp_test_operator','mcp-test-client','access','operator-down-family',now()+interval '15 minutes');
  UPDATE launch_control.mcp_operators SET active=false WHERE operator_id='mcp_test_operator';
  IF NOT EXISTS (SELECT 1 FROM launch_control.mcp_oauth_tokens WHERE token_hash=repeat('f',64) AND revoked_at IS NOT NULL) THEN RAISE EXCEPTION 'operator deactivation did not revoke OAuth tokens'; END IF;
END $$;
ROLLBACK;
-- MCP peer request authorization and one-time consumption checks.
BEGIN;
INSERT INTO launch_control.mcp_operators(operator_id, token_hash)
VALUES ('mcp_test_operator', repeat('a', 64));
INSERT INTO launch_control.mcp_operators(operator_id, token_hash)
VALUES ('mcp_test_peer', repeat('e', 64));
INSERT INTO launch_control.mcp_grants(operator_id, project, operation)
VALUES ('mcp_test_peer', 'postulador-mx', 'fleet.set');
INSERT INTO launch_control.mcp_requests(operation, project, payload, requested_by, status, expires_at)
VALUES ('fleet_set', 'postulador-mx', '{"fleet_id":"test","desired_n":1}'::jsonb,
        'mcp_test_operator', 'pending', now() + interval '1 minute');
DO $$ DECLARE rid bigint; row_count integer;
BEGIN
  SELECT id INTO rid FROM launch_control.mcp_requests WHERE requested_by='mcp_test_operator';
  UPDATE launch_control.mcp_requests SET status='used',confirmed_by='mcp_test_operator',used_at=now()
    WHERE id=rid AND status='pending' AND requested_by<>'mcp_test_operator' AND expires_at>now();
  GET DIAGNOSTICS row_count = ROW_COUNT;
  IF row_count <> 0 THEN RAISE EXCEPTION 'peer self-confirmation must be rejected'; END IF;
  UPDATE launch_control.mcp_requests SET payload='{"fleet_id":"tampered","desired_n":2}'::jsonb WHERE id=rid;
  UPDATE launch_control.mcp_requests SET status='used',confirmed_by='mcp_test_peer',used_at=now()
    WHERE id=rid AND status='pending' AND requested_by<>'mcp_test_peer' AND expires_at>now()
      AND payload='{"fleet_id":"test","desired_n":1}'::jsonb;
  GET DIAGNOSTICS row_count = ROW_COUNT;
  IF row_count <> 0 THEN RAISE EXCEPTION 'altered peer payload must be rejected'; END IF;
  UPDATE launch_control.mcp_requests SET payload='{"fleet_id":"test","desired_n":1}'::jsonb WHERE id=rid;
  UPDATE launch_control.mcp_requests SET status='used',confirmed_by='mcp_test_peer',used_at=now()
    WHERE id=rid AND status='pending' AND requested_by<>'mcp_test_peer' AND expires_at>now()
      AND payload='{"fleet_id":"test","desired_n":1}'::jsonb;
  GET DIAGNOSTICS row_count = ROW_COUNT;
  IF row_count <> 1 THEN RAISE EXCEPTION 'peer request should be consumed once'; END IF;
  UPDATE launch_control.mcp_requests SET status='used',confirmed_by='mcp_test_peer',used_at=now()
    WHERE id=rid AND status='pending' AND requested_by<>'mcp_test_peer' AND expires_at>now();
  GET DIAGNOSTICS row_count = ROW_COUNT;
  IF row_count <> 0 THEN RAISE EXCEPTION 'peer request reuse must be rejected'; END IF;
  INSERT INTO launch_control.mcp_requests(operation,project,payload,requested_by,status,expires_at)
    VALUES('fleet_set','postulador-mx','{}'::jsonb,'mcp_test_operator','pending',now()-interval '1 second');
  UPDATE launch_control.mcp_requests SET status='used',confirmed_by='mcp_test_peer',used_at=now()
    WHERE status='pending' AND expires_at>now() AND payload='{}'::jsonb;
  GET DIAGNOSTICS row_count = ROW_COUNT;
  IF row_count <> 0 THEN RAISE EXCEPTION 'expired peer request must be rejected'; END IF;
  UPDATE launch_control.mcp_requests SET status='expired'
    WHERE status='pending' AND requested_by='mcp_test_operator' AND expires_at<=now();
  IF NOT EXISTS(SELECT 1 FROM launch_control.mcp_requests WHERE requested_by='mcp_test_operator' AND status='expired') THEN
    RAISE EXCEPTION 'expired peer request should be marked expired';
  END IF;
END $$;
ROLLBACK;
