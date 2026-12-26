-- Identidad de operadores. Aplicar después de db/missions.sql.
CREATE TABLE IF NOT EXISTS launch_control.operators (
  operator text PRIMARY KEY, kind text NOT NULL, enabled boolean NOT NULL DEFAULT true,
  token_hash text, created_at timestamptz NOT NULL DEFAULT now(), rotated_at timestamptz,
  notes text, CHECK (operator <> '')
);
-- El bloqueo por intentos fallidos no es fiable dentro de una transacción SQL
-- que luego aborta y permite DoS contra el nombre declarado.
DROP FUNCTION IF EXISTS launch_control.operadores_listar();
ALTER TABLE launch_control.operators DROP COLUMN IF EXISTS failed_attempts;
ALTER TABLE launch_control.operators DROP COLUMN IF EXISTS locked_until;
CREATE TABLE IF NOT EXISTS launch_control.identity_config (
  singleton boolean PRIMARY KEY DEFAULT true CHECK(singleton),
  enforce_identity text NOT NULL DEFAULT 'off' CHECK(enforce_identity IN ('off','warn','on'))
);
INSERT INTO launch_control.identity_config(singleton) VALUES(true) ON CONFLICT DO NOTHING;
CREATE TABLE IF NOT EXISTS launch_control.operator_roles (
  role_name name PRIMARY KEY, operator text NOT NULL REFERENCES launch_control.operators(operator)
);
-- No se requiere pgcrypto: sha256(bytea) y gen_random_uuid() son funciones
-- nativas en PostgreSQL moderno y están disponibles en PGlite.

CREATE OR REPLACE FUNCTION launch_control.operador_alta(p_operator text,p_kind text,p_notes text DEFAULT NULL)
RETURNS text LANGUAGE plpgsql SECURITY DEFINER SET search_path=launch_control,pg_temp AS $$
DECLARE t text;
BEGIN
 IF p_operator IS NULL OR btrim(p_operator)='' OR p_kind IS NULL OR btrim(p_kind)='' THEN RAISE EXCEPTION 'operador y tipo obligatorios'; END IF;
 t:=replace(gen_random_uuid()::text,'-','')||replace(gen_random_uuid()::text,'-','')||replace(gen_random_uuid()::text,'-','');
 INSERT INTO operators(operator,kind,token_hash,notes) VALUES(p_operator,p_kind,encode(sha256(convert_to(t,'UTF8')),'hex'),p_notes);
 RETURN t;
END $$;
CREATE OR REPLACE FUNCTION launch_control.operador_rotar(p_operator text)
RETURNS text LANGUAGE plpgsql SECURITY DEFINER SET search_path=launch_control,pg_temp AS $$
DECLARE t text;
BEGIN
 t:=replace(gen_random_uuid()::text,'-','')||replace(gen_random_uuid()::text,'-','')||replace(gen_random_uuid()::text,'-','');
 UPDATE operators SET token_hash=encode(sha256(convert_to(t,'UTF8')),'hex'),rotated_at=now() WHERE operator=p_operator AND enabled;
 IF NOT FOUND THEN RAISE EXCEPTION 'operador inexistente o deshabilitado'; END IF; RETURN t;
END $$;
CREATE OR REPLACE FUNCTION launch_control.operador_baja(p_operator text)
RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path=launch_control,pg_temp AS $$
BEGIN UPDATE operators SET enabled=false,token_hash=NULL WHERE operator=p_operator; RETURN FOUND; END $$;

CREATE OR REPLACE FUNCTION launch_control.operador_actual()
RETURNS text LANGUAGE plpgsql SECURITY DEFINER SET search_path=launch_control,pg_temp AS $$
DECLARE t text; h text; o text; r text; i integer; diff integer; stored text;
BEGIN
 t:=current_setting('launch_control.operator_token',true);
 IF t IS NOT NULL AND t<>'' THEN
   h:=encode(sha256(convert_to(t,'UTF8')),'hex');
   -- XOR recorre todos los candidatos de igual longitud (no comparación temprana).
   FOR stored,o IN SELECT token_hash,operator FROM operators WHERE enabled AND token_hash IS NOT NULL LOOP
     IF length(stored)=length(h) THEN diff:=0; FOR i IN 1..length(h) LOOP diff:=diff | (ascii(substr(stored,i,1)) # ascii(substr(h,i,1))); END LOOP; IF diff=0 THEN RETURN o; END IF; END IF;
   END LOOP;
   RETURN NULL;
 END IF;
 r:=current_setting('role',true);
 IF r IS NULL OR r='none' THEN r:=session_user; END IF;
 SELECT operator INTO o FROM operator_roles WHERE role_name=r::name;
 IF o IS NOT NULL AND EXISTS(SELECT 1 FROM operators WHERE operator=o AND enabled) THEN RETURN o; END IF;
 RETURN NULL;
END $$;

CREATE OR REPLACE FUNCTION launch_control._identity_actor(p_declared text)
RETURNS text LANGUAGE plpgsql SECURITY DEFINER SET search_path=launch_control,pg_temp AS $$
DECLARE who text; mode text;
BEGIN
 who:=operador_actual(); SELECT enforce_identity INTO mode FROM identity_config WHERE singleton;
 IF mode='on' AND who IS NULL THEN RETURN NULL; END IF;
 IF mode='warn' AND who IS NULL THEN RETURN coalesce(nullif(btrim(p_declared),''),'unknown'); END IF;
RETURN coalesce(who,nullif(btrim(p_declared),''),'unknown');
END $$;

-- Diagnóstico explícito: no aborta, no guarda el token ni su hash.
CREATE OR REPLACE FUNCTION launch_control.operador_verificar(p_declared text DEFAULT NULL)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=launch_control,pg_temp AS $$
DECLARE who text; token text;
BEGIN
 who:=operador_actual();
 token:=current_setting('launch_control.operator_token',true);
 IF who IS NULL AND token IS NOT NULL AND token<>'' THEN
   INSERT INTO audit(actor,action,scope,detail)
   VALUES('unknown','identity.invalid_token','identity',jsonb_build_object('declared_identity',p_declared,'identity_verified',false));
 END IF;
 RETURN jsonb_build_object('ok',who IS NOT NULL,'operator',who);
END $$;

CREATE OR REPLACE FUNCTION launch_control.identidad_modo(p_modo text)
RETURNS text LANGUAGE plpgsql SECURITY DEFINER SET search_path=launch_control,pg_temp AS $$
DECLARE prior text; actor text;
BEGIN
 IF p_modo IS NULL OR p_modo NOT IN ('off','warn','on') THEN RAISE EXCEPTION 'modo de identidad inválido'; END IF;
 SELECT enforce_identity INTO prior FROM identity_config WHERE singleton FOR UPDATE;
 UPDATE identity_config SET enforce_identity=p_modo WHERE singleton;
 actor:=coalesce(operador_actual(),'unknown');
 INSERT INTO audit(actor,action,scope,detail)
 VALUES(actor,'identity.mode_changed','identity',jsonb_build_object('from',prior,'to',p_modo));
 RETURN p_modo;
END $$;

CREATE FUNCTION launch_control.operadores_listar()
RETURNS TABLE(operator text,kind text,enabled boolean,created_at timestamptz,rotated_at timestamptz,notes text)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=launch_control,pg_temp AS $$
 SELECT o.operator,o.kind,o.enabled,o.created_at,o.rotated_at,o.notes
 FROM operators o ORDER BY o.operator
$$;

CREATE OR REPLACE FUNCTION launch_control._identity_detail(p_declared text,p_who text)
RETURNS jsonb LANGUAGE sql SECURITY DEFINER SET search_path=launch_control,pg_temp AS $$
 SELECT jsonb_build_object('authenticated_identity',launch_control.operador_actual(),'declared_identity',p_declared,'identity_verified',launch_control.operador_actual() IS NOT NULL)
$$;

CREATE OR REPLACE FUNCTION launch_control.mision_crear(p_project text,p_title text,p_prompt text,p_requested_by text,p_acceptance text DEFAULT NULL,p_priority integer DEFAULT 5,p_max_minutes integer DEFAULT 60,p_max_attempts integer DEFAULT 2,p_sandbox text DEFAULT 'workspace-write',p_network boolean DEFAULT NULL,p_idempotency_key text DEFAULT NULL)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=launch_control,pg_temp AS $$
DECLARE m missions%ROWTYPE; pr mission_projects%ROWTYPE; who text; mode text;
BEGIN
 who:=_identity_actor(p_requested_by); SELECT enforce_identity INTO mode FROM identity_config WHERE singleton;
 IF mode='on' AND who IS NULL THEN RAISE EXCEPTION 'identidad requerida'; END IF;
 IF p_idempotency_key IS NOT NULL THEN
   SELECT * INTO m FROM missions WHERE idempotency_key=p_idempotency_key;
   IF FOUND THEN
     IF mode='on' AND m.requested_by<>who THEN RAISE EXCEPTION 'identidad requerida'; END IF;
     RETURN to_jsonb(m);
   END IF;
 END IF;
 SELECT * INTO pr FROM mission_projects WHERE project=p_project;
 IF NOT FOUND OR NOT pr.enabled THEN RAISE EXCEPTION 'proyecto inexistente o deshabilitado'; END IF;
 IF p_prompt IS NULL OR length(btrim(p_prompt))=0 OR length(p_prompt)>20000 THEN RAISE EXCEPTION 'prompt vacío o supera 20000 caracteres'; END IF;
 IF p_priority NOT BETWEEN 1 AND 9 OR p_max_minutes NOT BETWEEN 5 AND 180 OR p_max_attempts NOT BETWEEN 1 AND 4 THEN RAISE EXCEPTION 'límites inválidos'; END IF;
 IF p_title IS NULL OR btrim(p_title)='' OR p_requested_by IS NULL OR btrim(p_requested_by)='' THEN RAISE EXCEPTION 'title y requested_by son obligatorios'; END IF;
 IF p_sandbox NOT IN ('read-only','workspace-write') THEN RAISE EXCEPTION 'sandbox inválido'; END IF;
 INSERT INTO missions(project,title,prompt,acceptance,priority,requested_by,sandbox,network,max_minutes,max_attempts,idempotency_key) VALUES(p_project,p_title,p_prompt,p_acceptance,p_priority,CASE WHEN mode='off' THEN p_requested_by ELSE who END,p_sandbox,coalesce(p_network,pr.default_network),p_max_minutes,p_max_attempts,p_idempotency_key) ON CONFLICT (idempotency_key) DO NOTHING RETURNING * INTO m;
 IF NOT FOUND THEN
   SELECT * INTO m FROM missions WHERE idempotency_key=p_idempotency_key;
   IF mode='on' AND m.requested_by<>who THEN RAISE EXCEPTION 'identidad requerida'; END IF;
 ELSE
   PERFORM mission_event(m.mission_id,CASE WHEN mode='off' THEN p_requested_by ELSE who END,'created',jsonb_build_object('project',p_project,'title',p_title,'identity',_identity_detail(p_requested_by,who),'identity_unverified',mode='warn' AND operador_actual() IS NULL));
 END IF; RETURN to_jsonb(m);
END $$;

CREATE OR REPLACE FUNCTION launch_control.mision_cancelar(p_id bigint,p_by text) RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=launch_control,pg_temp AS $$
DECLARE m missions%ROWTYPE; who text; mode text;
BEGIN who:=_identity_actor(p_by); SELECT enforce_identity INTO mode FROM identity_config WHERE singleton; IF mode='on' AND who IS NULL THEN RAISE EXCEPTION 'identidad requerida'; END IF; SELECT * INTO m FROM missions WHERE mission_id=p_id FOR UPDATE; IF NOT FOUND THEN RAISE EXCEPTION 'misión no encontrada'; END IF;
 IF p_by IS NULL OR btrim(p_by)='' THEN RAISE EXCEPTION 'actor obligatorio'; END IF;
 IF m.status='queued' THEN UPDATE missions SET status='cancelled',cancel_requested=true,ended_at=now(),updated_at=now() WHERE mission_id=p_id; ELSIF m.status='running' THEN UPDATE missions SET cancel_requested=true,updated_at=now() WHERE mission_id=p_id; ELSE RAISE EXCEPTION 'transición inválida desde %',m.status; END IF;
 PERFORM mission_event(p_id,CASE WHEN mode='off' THEN p_by ELSE who END,'cancel_requested',jsonb_build_object('prior_status',m.status,'identity',_identity_detail(p_by,who))); RETURN mision_estado(p_id,true); END $$;
CREATE OR REPLACE FUNCTION launch_control.mision_reintentar(p_id bigint,p_by text,p_nota text DEFAULT NULL) RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=launch_control,pg_temp AS $$
DECLARE m missions%ROWTYPE; who text; mode text;
BEGIN who:=_identity_actor(p_by); SELECT enforce_identity INTO mode FROM identity_config WHERE singleton; IF mode='on' AND who IS NULL THEN RAISE EXCEPTION 'identidad requerida'; END IF; SELECT * INTO m FROM missions WHERE mission_id=p_id FOR UPDATE; IF NOT FOUND THEN RAISE EXCEPTION 'misión no encontrada'; END IF;
 IF p_by IS NULL OR btrim(p_by)='' THEN RAISE EXCEPTION 'actor obligatorio'; END IF; IF m.status NOT IN ('failed','cancelled','blocked') OR (SELECT count(*) FROM mission_attempts WHERE mission_id=p_id AND outcome IS DISTINCT FROM 'blocked')>=m.max_attempts+1 THEN RAISE EXCEPTION 'transición o número de intentos inválido'; END IF;
 UPDATE missions SET status='queued',cancel_requested=false,lease_owner=NULL,lease_until=NULL,ended_at=NULL,updated_at=now(),acceptance=CASE WHEN p_nota IS NULL THEN acceptance ELSE coalesce(acceptance||E'\n\n','')||'Nota de reintento: '||p_nota END WHERE mission_id=p_id;
 PERFORM mission_event(p_id,CASE WHEN mode='off' THEN p_by ELSE who END,'retry_queued',jsonb_build_object('note',p_nota,'identity',_identity_detail(p_by,who))); RETURN mision_estado(p_id,true); END $$;
CREATE OR REPLACE FUNCTION launch_control.mision_aprobar(p_id bigint,p_by text) RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=launch_control,pg_temp AS $$
DECLARE m missions%ROWTYPE; who text; mode text;
BEGIN who:=_identity_actor(p_by); SELECT enforce_identity INTO mode FROM identity_config WHERE singleton; IF mode='on' AND who IS NULL THEN RAISE EXCEPTION 'identidad requerida'; END IF; SELECT * INTO m FROM missions WHERE mission_id=p_id FOR UPDATE; IF NOT FOUND THEN RAISE EXCEPTION 'misión no encontrada'; END IF;
 IF p_by IS NULL OR btrim(p_by)='' THEN RAISE EXCEPTION 'revisor obligatorio'; END IF; IF m.status<>'review' THEN RAISE EXCEPTION 'transición inválida desde %',m.status; END IF; IF (mode='off' AND m.requested_by=p_by) OR (mode<>'off' AND who IS NOT NULL AND m.requested_by=who) THEN RAISE EXCEPTION 'el solicitante no puede aprobar su propia misión'; END IF;
 UPDATE missions SET status='completed',ended_at=now(),updated_at=now() WHERE mission_id=p_id; PERFORM mission_event(p_id,CASE WHEN mode='off' THEN p_by ELSE who END,'approved',jsonb_build_object('identity',_identity_detail(p_by,who))); RETURN mision_estado(p_id,true); END $$;
CREATE OR REPLACE FUNCTION launch_control.mision_rechazar(p_id bigint,p_by text,p_motivo text) RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=launch_control,pg_temp AS $$
DECLARE m missions%ROWTYPE; who text; mode text;
BEGIN who:=_identity_actor(p_by); SELECT enforce_identity INTO mode FROM identity_config WHERE singleton; IF mode='on' AND who IS NULL THEN RAISE EXCEPTION 'identidad requerida'; END IF; SELECT * INTO m FROM missions WHERE mission_id=p_id FOR UPDATE; IF NOT FOUND THEN RAISE EXCEPTION 'misión no encontrada'; END IF;
 IF p_by IS NULL OR btrim(p_by)='' THEN RAISE EXCEPTION 'revisor obligatorio'; END IF; IF m.status<>'review' OR p_motivo IS NULL OR btrim(p_motivo)='' THEN RAISE EXCEPTION 'motivo requerido o transición inválida'; END IF;
 UPDATE missions SET status='failed',result_summary=p_motivo,ended_at=now(),updated_at=now() WHERE mission_id=p_id; PERFORM mission_event(p_id,CASE WHEN mode='off' THEN p_by ELSE who END,'rejected',jsonb_build_object('reason',p_motivo,'identity',_identity_detail(p_by,who))); RETURN mision_estado(p_id,true); END $$;

REVOKE ALL ON launch_control.operators,launch_control.identity_config,launch_control.operator_roles FROM PUBLIC;
REVOKE ALL ON FUNCTION launch_control.operador_alta(text,text,text),launch_control.operador_rotar(text),launch_control.operador_baja(text),launch_control.operador_actual(),launch_control._identity_actor(text),launch_control.operador_verificar(text),launch_control._identity_detail(text,text),launch_control.identidad_modo(text),launch_control.operadores_listar() FROM PUBLIC;
REVOKE ALL ON FUNCTION launch_control.mision_crear(text,text,text,text,text,integer,integer,integer,text,boolean,text),launch_control.mision_cancelar(bigint,text),launch_control.mision_reintentar(bigint,text,text),launch_control.mision_aprobar(bigint,text),launch_control.mision_rechazar(bigint,text,text) FROM PUBLIC;
DO $$ DECLARE sig text; BEGIN
 IF EXISTS(SELECT 1 FROM pg_roles WHERE rolname='anon') THEN REVOKE ALL ON launch_control.operators,launch_control.identity_config,launch_control.operator_roles FROM anon; END IF;
 IF EXISTS(SELECT 1 FROM pg_roles WHERE rolname='authenticated') THEN REVOKE ALL ON launch_control.operators,launch_control.identity_config,launch_control.operator_roles FROM authenticated; END IF;
 FOREACH sig IN ARRAY ARRAY['launch_control.operador_alta(text,text,text)','launch_control.operador_rotar(text)','launch_control.operador_baja(text)','launch_control.operador_actual()','launch_control._identity_actor(text)','launch_control.operador_verificar(text)','launch_control._identity_detail(text,text)','launch_control.identidad_modo(text)','launch_control.operadores_listar()','launch_control.mision_crear(text,text,text,text,text,integer,integer,integer,text,boolean,text)','launch_control.mision_cancelar(bigint,text)','launch_control.mision_reintentar(bigint,text,text)','launch_control.mision_aprobar(bigint,text)','launch_control.mision_rechazar(bigint,text,text)'] LOOP
   IF EXISTS(SELECT 1 FROM pg_roles WHERE rolname='anon') THEN EXECUTE format('REVOKE ALL ON FUNCTION %s FROM anon',sig); END IF;
   IF EXISTS(SELECT 1 FROM pg_roles WHERE rolname='authenticated') THEN EXECUTE format('REVOKE ALL ON FUNCTION %s FROM authenticated',sig); END IF;
 END LOOP;
END $$;
DO $$ BEGIN IF EXISTS(SELECT 1 FROM pg_roles WHERE rolname='lc_agent') THEN GRANT EXECUTE ON FUNCTION launch_control.operador_actual(),launch_control.operador_verificar(text) TO lc_agent; END IF; END $$;
