-- Persistent OAuth state. Values are opaque SHA-256 digests, never bearer credentials.
CREATE TABLE IF NOT EXISTS launch_control.mcp_oauth_clients (
 client_id text PRIMARY KEY, redirect_uris jsonb NOT NULL CHECK(jsonb_typeof(redirect_uris)='array'), created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS launch_control.mcp_oauth_codes (
 code_hash text PRIMARY KEY CHECK(code_hash ~ '^[0-9a-f]{64}$'), client_id text NOT NULL REFERENCES launch_control.mcp_oauth_clients,
 redirect_uri text NOT NULL, code_challenge text NOT NULL, operator_id text NOT NULL REFERENCES launch_control.mcp_operators,
 expires_at timestamptz NOT NULL, consumed_at timestamptz
);
ALTER TABLE launch_control.mcp_oauth_codes ADD COLUMN IF NOT EXISTS consumed_at timestamptz;
CREATE TABLE IF NOT EXISTS launch_control.mcp_oauth_tokens (
 token_hash text PRIMARY KEY CHECK(token_hash ~ '^[0-9a-f]{64}$'), operator_id text NOT NULL REFERENCES launch_control.mcp_operators,
 client_id text NOT NULL REFERENCES launch_control.mcp_oauth_clients, kind text NOT NULL CHECK(kind IN ('access','refresh')),
 family_id text NOT NULL, expires_at timestamptz NOT NULL, revoked_at timestamptz
);
ALTER TABLE launch_control.mcp_oauth_tokens ADD COLUMN IF NOT EXISTS family_id text;
UPDATE launch_control.mcp_oauth_tokens SET family_id=token_hash WHERE family_id IS NULL;
ALTER TABLE launch_control.mcp_oauth_tokens ALTER COLUMN family_id SET NOT NULL;
CREATE INDEX IF NOT EXISTS mcp_oauth_tokens_family ON launch_control.mcp_oauth_tokens(family_id);
CREATE TABLE IF NOT EXISTS launch_control.mcp_oauth_csrf(nonce text PRIMARY KEY, expires_at timestamptz NOT NULL);
CREATE TABLE IF NOT EXISTS launch_control.mcp_oauth_attempts(bucket text NOT NULL, subject text NOT NULL, window_start timestamptz NOT NULL, attempts integer NOT NULL, PRIMARY KEY(bucket,subject));
CREATE OR REPLACE FUNCTION launch_control.mcp_oauth_operator_changed() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,launch_control AS $$
BEGIN
  IF (OLD.active AND NOT NEW.active) OR OLD.token_hash<>NEW.token_hash THEN
    UPDATE launch_control.mcp_oauth_tokens SET revoked_at=coalesce(revoked_at,now()) WHERE operator_id=OLD.operator_id;
    DELETE FROM launch_control.mcp_oauth_codes WHERE operator_id=OLD.operator_id;
  END IF;
  RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS mcp_oauth_operator_changed ON launch_control.mcp_operators;
CREATE TRIGGER mcp_oauth_operator_changed AFTER UPDATE OF active,token_hash ON launch_control.mcp_operators
FOR EACH ROW EXECUTE FUNCTION launch_control.mcp_oauth_operator_changed();
CREATE OR REPLACE FUNCTION launch_control.mcp_oauth_register(p_id text,p_uris jsonb,p_max integer) RETURNS text
LANGUAGE plpgsql SECURITY INVOKER SET search_path=pg_catalog,launch_control AS $$
BEGIN
  PERFORM pg_advisory_xact_lock(hashtext('launch_control.mcp_oauth_clients'));
  IF (SELECT count(*) FROM launch_control.mcp_oauth_clients)>=p_max THEN RETURN NULL; END IF;
  INSERT INTO launch_control.mcp_oauth_clients(client_id,redirect_uris) VALUES(p_id,p_uris);
  RETURN p_id;
END $$;
CREATE OR REPLACE FUNCTION launch_control.mcp_oauth_rotate(p_old text,p_access text,p_refresh text,p_client text,p_now timestamptz,p_access_exp timestamptz,p_refresh_exp timestamptz) RETURNS text
LANGUAGE plpgsql SECURITY INVOKER SET search_path=pg_catalog,launch_control AS $$
DECLARE t launch_control.mcp_oauth_tokens%ROWTYPE;
BEGIN
  SELECT * INTO t FROM launch_control.mcp_oauth_tokens WHERE token_hash=p_old AND kind='refresh' FOR UPDATE;
  IF NOT FOUND THEN RETURN NULL; END IF;
  IF t.revoked_at IS NOT NULL OR t.expires_at<=p_now OR t.client_id<>p_client THEN
    UPDATE launch_control.mcp_oauth_tokens SET revoked_at=coalesce(revoked_at,p_now) WHERE family_id=t.family_id;
    RETURN NULL;
  END IF;
  UPDATE launch_control.mcp_oauth_tokens SET revoked_at=p_now WHERE token_hash=p_old;
  INSERT INTO launch_control.mcp_oauth_tokens(token_hash,operator_id,client_id,kind,family_id,expires_at) VALUES
    (p_access,t.operator_id,t.client_id,'access',t.family_id,p_access_exp),
    (p_refresh,t.operator_id,t.client_id,'refresh',t.family_id,p_refresh_exp);
  RETURN t.operator_id;
END $$;
CREATE OR REPLACE FUNCTION launch_control.mcp_oauth_attempt_allowed(p_ip text,p_client text,p_now timestamptz) RETURNS boolean
LANGUAGE plpgsql SECURITY INVOKER SET search_path=pg_catalog,launch_control AS $$
DECLARE n integer;
BEGIN
  INSERT INTO launch_control.mcp_oauth_attempts(bucket,subject,window_start,attempts) VALUES('ip',p_ip,p_now,1)
    ON CONFLICT(bucket,subject) DO UPDATE SET window_start=CASE WHEN p_now-launch_control.mcp_oauth_attempts.window_start>=interval '5 minutes' THEN p_now ELSE launch_control.mcp_oauth_attempts.window_start END,
      attempts=CASE WHEN p_now-launch_control.mcp_oauth_attempts.window_start>=interval '5 minutes' THEN 1 ELSE launch_control.mcp_oauth_attempts.attempts+1 END
    RETURNING attempts INTO n;
  IF n>10 THEN RETURN false; END IF;
  INSERT INTO launch_control.mcp_oauth_attempts(bucket,subject,window_start,attempts) VALUES('client',p_client,p_now,1)
    ON CONFLICT(bucket,subject) DO UPDATE SET window_start=CASE WHEN p_now-launch_control.mcp_oauth_attempts.window_start>=interval '5 minutes' THEN p_now ELSE launch_control.mcp_oauth_attempts.window_start END,
      attempts=CASE WHEN p_now-launch_control.mcp_oauth_attempts.window_start>=interval '5 minutes' THEN 1 ELSE launch_control.mcp_oauth_attempts.attempts+1 END
    RETURNING attempts INTO n;
  RETURN n<=20;
END $$;
DO $$ DECLARE r text; BEGIN
  REVOKE ALL ON launch_control.mcp_oauth_clients, launch_control.mcp_oauth_codes, launch_control.mcp_oauth_tokens, launch_control.mcp_oauth_csrf, launch_control.mcp_oauth_attempts FROM PUBLIC;
  REVOKE ALL ON FUNCTION launch_control.mcp_oauth_attempt_allowed(text,text,timestamptz) FROM PUBLIC;
  REVOKE ALL ON FUNCTION launch_control.mcp_oauth_operator_changed() FROM PUBLIC;
  REVOKE ALL ON FUNCTION launch_control.mcp_oauth_register(text,jsonb,integer) FROM PUBLIC;
  REVOKE ALL ON FUNCTION launch_control.mcp_oauth_rotate(text,text,text,text,timestamptz,timestamptz,timestamptz) FROM PUBLIC;
  FOREACH r IN ARRAY ARRAY['anon','authenticated'] LOOP
    IF EXISTS(SELECT 1 FROM pg_roles WHERE rolname=r) THEN
      EXECUTE format('REVOKE ALL ON launch_control.mcp_oauth_clients, launch_control.mcp_oauth_codes, launch_control.mcp_oauth_tokens, launch_control.mcp_oauth_csrf, launch_control.mcp_oauth_attempts FROM %I',r);
      EXECUTE format('REVOKE ALL ON FUNCTION launch_control.mcp_oauth_attempt_allowed(text,text,timestamptz) FROM %I',r);
      EXECUTE format('REVOKE ALL ON FUNCTION launch_control.mcp_oauth_register(text,jsonb,integer) FROM %I',r);
      EXECUTE format('REVOKE ALL ON FUNCTION launch_control.mcp_oauth_rotate(text,text,text,text,timestamptz,timestamptz,timestamptz) FROM %I',r);
    END IF;
  END LOOP;
  FOREACH r IN ARRAY ARRAY['lc_agent','lc_mcp'] LOOP
    IF EXISTS(SELECT 1 FROM pg_roles WHERE rolname=r) THEN
      EXECUTE format('GRANT SELECT,INSERT ON launch_control.mcp_oauth_clients TO %I',r);
      EXECUTE format('GRANT SELECT ON launch_control.mcp_operators TO %I',r);
      EXECUTE format('GRANT SELECT,INSERT,UPDATE,DELETE ON launch_control.mcp_oauth_codes,launch_control.mcp_oauth_tokens,launch_control.mcp_oauth_csrf,launch_control.mcp_oauth_attempts TO %I',r);
      EXECUTE format('GRANT EXECUTE ON FUNCTION launch_control.mcp_oauth_attempt_allowed(text,text,timestamptz) TO %I',r);
      EXECUTE format('GRANT EXECUTE ON FUNCTION launch_control.mcp_oauth_register(text,jsonb,integer) TO %I',r);
      EXECUTE format('GRANT EXECUTE ON FUNCTION launch_control.mcp_oauth_rotate(text,text,text,text,timestamptz,timestamptz,timestamptz) TO %I',r);
    END IF;
  END LOOP;
END $$;
