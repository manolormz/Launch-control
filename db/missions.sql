CREATE SCHEMA IF NOT EXISTS launch_control;

CREATE TABLE IF NOT EXISTS launch_control.mission_projects (
  project text PRIMARY KEY,
  repo text,
  enabled boolean NOT NULL DEFAULT true,
  max_parallel integer NOT NULL DEFAULT 2 CHECK (max_parallel > 0),
  default_network boolean NOT NULL DEFAULT false,
  notes text
);

CREATE TABLE IF NOT EXISTS launch_control.missions (
  mission_id bigserial PRIMARY KEY,
  project text NOT NULL REFERENCES launch_control.mission_projects(project),
  title text NOT NULL,
  prompt text NOT NULL,
  acceptance text,
  priority integer NOT NULL DEFAULT 5 CHECK(priority BETWEEN 1 AND 9),
  status text NOT NULL DEFAULT 'queued' CHECK(status IN ('queued','running','review','completed','failed','cancelled','blocked')),
  requested_by text NOT NULL,
  sandbox text NOT NULL DEFAULT 'workspace-write' CHECK(sandbox IN ('read-only','workspace-write')),
  network boolean NOT NULL,
  max_minutes integer NOT NULL DEFAULT 60 CHECK(max_minutes BETWEEN 5 AND 180),
  max_attempts integer NOT NULL DEFAULT 2 CHECK(max_attempts BETWEEN 1 AND 4),
  attempts integer NOT NULL DEFAULT 0,
  lease_owner text,
  lease_until timestamptz,
  cancel_requested boolean NOT NULL DEFAULT false,
  result_summary text,
  report text,
  idempotency_key text UNIQUE,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  started_at timestamptz,
  ended_at timestamptz
);

CREATE TABLE IF NOT EXISTS launch_control.mission_attempts (
  attempt_id bigserial PRIMARY KEY,
  mission_id bigint NOT NULL REFERENCES launch_control.missions(mission_id) ON DELETE CASCADE,
  n integer NOT NULL,
  worker text NOT NULL,
  pid integer,
  started_at timestamptz NOT NULL DEFAULT now(),
  ended_at timestamptz,
  exit_code integer,
  outcome text CHECK(outcome IN ('ok','error','timeout','cancelled','lost','blocked')),
  diagnosis text,
  log_tail text,
  UNIQUE(mission_id,n)
);

ALTER TABLE launch_control.mission_attempts DROP CONSTRAINT IF EXISTS mission_attempts_outcome_check;
ALTER TABLE launch_control.mission_attempts ADD CONSTRAINT mission_attempts_outcome_check CHECK(outcome IN ('ok','error','timeout','cancelled','lost','blocked'));

CREATE TABLE IF NOT EXISTS launch_control.mission_events (
  id bigserial PRIMARY KEY,
  mission_id bigint NOT NULL REFERENCES launch_control.missions(mission_id) ON DELETE CASCADE,
  at timestamptz NOT NULL DEFAULT now(),
  actor text NOT NULL,
  kind text NOT NULL,
  detail jsonb NOT NULL DEFAULT '{}'::jsonb
);

CREATE OR REPLACE FUNCTION launch_control.mission_event(p_id bigint,p_actor text,p_kind text,p_detail jsonb DEFAULT '{}'::jsonb)
RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path = launch_control, pg_temp AS $$
BEGIN
  INSERT INTO mission_events(mission_id,actor,kind,detail) VALUES(p_id,p_actor,p_kind,coalesce(p_detail,'{}'::jsonb));
  INSERT INTO audit(at,actor,action,scope,detail)
  VALUES(clock_timestamp(),coalesce(p_actor,'unknown'),'mission.'||p_kind,'mission:'||p_id::text,
         jsonb_build_object('mission_id',p_id,'kind',p_kind,'detail',coalesce(p_detail,'{}'::jsonb)));
END $$;

CREATE OR REPLACE FUNCTION launch_control.mision_crear(
 p_project text,p_title text,p_prompt text,p_requested_by text,p_acceptance text DEFAULT NULL,
 p_priority integer DEFAULT 5,p_max_minutes integer DEFAULT 60,p_max_attempts integer DEFAULT 2,
 p_sandbox text DEFAULT 'workspace-write',p_network boolean DEFAULT NULL,p_idempotency_key text DEFAULT NULL)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path = launch_control, pg_temp AS $$
DECLARE m missions%ROWTYPE; pr mission_projects%ROWTYPE; created boolean;
BEGIN
 IF p_idempotency_key IS NOT NULL THEN SELECT * INTO m FROM missions WHERE idempotency_key=p_idempotency_key; IF FOUND THEN RETURN to_jsonb(m); END IF; END IF;
 SELECT * INTO pr FROM mission_projects WHERE project=p_project;
 IF NOT FOUND OR NOT pr.enabled THEN RAISE EXCEPTION 'proyecto inexistente o deshabilitado'; END IF;
 IF p_prompt IS NULL OR length(btrim(p_prompt))=0 OR length(p_prompt)>20000 THEN RAISE EXCEPTION 'prompt vacío o supera 20000 caracteres'; END IF;
 IF p_priority NOT BETWEEN 1 AND 9 OR p_max_minutes NOT BETWEEN 5 AND 180 OR p_max_attempts NOT BETWEEN 1 AND 4 THEN RAISE EXCEPTION 'límites inválidos'; END IF;
 IF p_title IS NULL OR btrim(p_title)='' OR p_requested_by IS NULL OR btrim(p_requested_by)='' THEN RAISE EXCEPTION 'title y requested_by son obligatorios'; END IF;
 IF p_sandbox NOT IN ('read-only','workspace-write') THEN RAISE EXCEPTION 'sandbox inválido'; END IF;
 INSERT INTO missions(project,title,prompt,acceptance,priority,requested_by,sandbox,network,max_minutes,max_attempts,idempotency_key)
 VALUES(p_project,p_title,p_prompt,p_acceptance,p_priority,p_requested_by,p_sandbox,coalesce(p_network,pr.default_network),p_max_minutes,p_max_attempts,p_idempotency_key)
 ON CONFLICT (idempotency_key) DO NOTHING RETURNING * INTO m;
 created := FOUND;
 IF NOT created THEN
   SELECT * INTO m FROM missions WHERE idempotency_key=p_idempotency_key;
 END IF;
 IF created THEN
   PERFORM mission_event(m.mission_id,p_requested_by,'created',jsonb_build_object('project',p_project,'title',p_title));
 END IF;
 RETURN to_jsonb(m);
END $$;

CREATE OR REPLACE FUNCTION launch_control.mision_estado(p_id bigint,p_full boolean DEFAULT false)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path = launch_control, pg_temp AS $$
DECLARE m missions%ROWTYPE;
BEGIN SELECT * INTO m FROM missions WHERE mission_id=p_id; IF NOT FOUND THEN RAISE EXCEPTION 'misión no encontrada'; END IF;
 RETURN jsonb_build_object('mission',CASE WHEN p_full THEN to_jsonb(m) ELSE to_jsonb(m)-'prompt' END,
 'attempts',coalesce((SELECT jsonb_agg(to_jsonb(a) ORDER BY n) FROM mission_attempts a WHERE a.mission_id=p_id),'[]'::jsonb));
END $$;

CREATE OR REPLACE FUNCTION launch_control.misiones_listar(p_project text DEFAULT NULL,p_status text DEFAULT NULL,p_limit integer DEFAULT 50)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path = launch_control, pg_temp AS $$
BEGIN IF p_limit<1 OR p_limit>200 THEN RAISE EXCEPTION 'limit debe estar entre 1 y 200'; END IF;
 IF p_status IS NOT NULL AND p_status NOT IN ('queued','running','review','completed','failed','cancelled','blocked') THEN RAISE EXCEPTION 'status inválido'; END IF;
 RETURN coalesce((SELECT jsonb_agg(to_jsonb(x)-'prompt' ORDER BY priority DESC,created_at) FROM (SELECT * FROM missions WHERE (p_project IS NULL OR project=p_project) AND (p_status IS NULL OR status=p_status) ORDER BY priority DESC,created_at LIMIT p_limit) x),'[]'::jsonb);
END $$;

CREATE OR REPLACE FUNCTION launch_control.mision_cancelar(p_id bigint,p_by text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = launch_control, pg_temp AS $$ DECLARE m missions%ROWTYPE;
BEGIN SELECT * INTO m FROM missions WHERE mission_id=p_id FOR UPDATE; IF NOT FOUND THEN RAISE EXCEPTION 'misión no encontrada'; END IF;
 IF p_by IS NULL OR btrim(p_by)='' THEN RAISE EXCEPTION 'actor obligatorio'; END IF;
 IF m.status='queued' THEN UPDATE missions SET status='cancelled',cancel_requested=true,ended_at=now(),updated_at=now() WHERE mission_id=p_id;
 ELSIF m.status='running' THEN UPDATE missions SET cancel_requested=true,updated_at=now() WHERE mission_id=p_id;
 ELSE RAISE EXCEPTION 'transición inválida desde %',m.status; END IF;
 PERFORM mission_event(p_id,p_by,'cancel_requested',jsonb_build_object('prior_status',m.status)); RETURN mision_estado(p_id,true);
END $$;

CREATE OR REPLACE FUNCTION launch_control.mision_reintentar(p_id bigint,p_by text,p_nota text DEFAULT NULL) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = launch_control, pg_temp AS $$ DECLARE m missions%ROWTYPE;
BEGIN SELECT * INTO m FROM missions WHERE mission_id=p_id FOR UPDATE; IF NOT FOUND THEN RAISE EXCEPTION 'misión no encontrada'; END IF;
 IF p_by IS NULL OR btrim(p_by)='' THEN RAISE EXCEPTION 'actor obligatorio'; END IF;
 IF m.status NOT IN ('failed','cancelled','blocked') OR (SELECT count(*) FROM mission_attempts WHERE mission_id=p_id AND outcome IS DISTINCT FROM 'blocked')>=m.max_attempts+1 THEN RAISE EXCEPTION 'transición o número de intentos inválido'; END IF;
 UPDATE missions SET status='queued',cancel_requested=false,lease_owner=NULL,lease_until=NULL,ended_at=NULL,updated_at=now(),acceptance=CASE WHEN p_nota IS NULL THEN acceptance ELSE coalesce(acceptance||E'\n\n','')||'Nota de reintento: '||p_nota END WHERE mission_id=p_id;
 PERFORM mission_event(p_id,p_by,'retry_queued',jsonb_build_object('note',p_nota)); RETURN mision_estado(p_id,true);
END $$;

CREATE OR REPLACE FUNCTION launch_control.mision_aprobar(p_id bigint,p_by text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = launch_control, pg_temp AS $$ DECLARE m missions%ROWTYPE;
BEGIN SELECT * INTO m FROM missions WHERE mission_id=p_id FOR UPDATE; IF NOT FOUND THEN RAISE EXCEPTION 'misión no encontrada'; END IF;
 IF p_by IS NULL OR btrim(p_by)='' THEN RAISE EXCEPTION 'revisor obligatorio'; END IF;
 IF m.status<>'review' THEN RAISE EXCEPTION 'transición inválida desde %',m.status; END IF;
 IF m.requested_by=p_by THEN RAISE EXCEPTION 'el solicitante no puede aprobar su propia misión'; END IF;
 UPDATE missions SET status='completed',ended_at=now(),updated_at=now() WHERE mission_id=p_id; PERFORM mission_event(p_id,p_by,'approved'); RETURN mision_estado(p_id,true);
END $$;

CREATE OR REPLACE FUNCTION launch_control.mision_rechazar(p_id bigint,p_by text,p_motivo text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = launch_control, pg_temp AS $$ DECLARE m missions%ROWTYPE;
BEGIN SELECT * INTO m FROM missions WHERE mission_id=p_id FOR UPDATE; IF NOT FOUND THEN RAISE EXCEPTION 'misión no encontrada'; END IF;
 IF p_by IS NULL OR btrim(p_by)='' THEN RAISE EXCEPTION 'revisor obligatorio'; END IF;
 IF m.status<>'review' OR p_motivo IS NULL OR btrim(p_motivo)='' THEN RAISE EXCEPTION 'motivo requerido o transición inválida'; END IF;
 UPDATE missions SET status='failed',result_summary=p_motivo,ended_at=now(),updated_at=now() WHERE mission_id=p_id; PERFORM mission_event(p_id,p_by,'rejected',jsonb_build_object('reason',p_motivo)); RETURN mision_estado(p_id,true);
END $$;

CREATE OR REPLACE FUNCTION launch_control.mision_tomar(p_worker text,p_lease_seconds integer DEFAULT 120) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = launch_control, pg_temp AS $$ DECLARE m missions%ROWTYPE; pr mission_projects%ROWTYPE; aid bigint;
BEGIN IF p_worker IS NULL OR btrim(p_worker)='' OR p_lease_seconds NOT BETWEEN 1 AND 3600 THEN RAISE EXCEPTION 'worker/lease inválido'; END IF;
 -- Serializa conteo y reserva para que max_parallel se evalúe tras la toma anterior.
 PERFORM pg_advisory_xact_lock(hashtextextended('launch_control.mision_tomar',0));
 SELECT q.* INTO m FROM missions q JOIN mission_projects p USING(project) WHERE q.status='queued' AND p.enabled
 AND NOT EXISTS(SELECT 1 FROM flags f WHERE f.kill AND (f.scope='global' OR f.scope='project:'||q.project))
 AND NOT EXISTS(SELECT 1 FROM budgets b WHERE b.project=q.project AND b.auto_stop AND b.token_cap>0 AND b.tokens_used>=b.token_cap)
 AND (SELECT count(*) FROM missions r WHERE r.project=q.project AND r.status='running') < p.max_parallel
 ORDER BY q.priority DESC,q.created_at FOR UPDATE OF q SKIP LOCKED LIMIT 1;
 IF NOT FOUND THEN RETURN NULL; END IF;
 UPDATE missions SET status='running',attempts=attempts+1,lease_owner=p_worker,lease_until=now()+make_interval(secs=>p_lease_seconds),started_at=coalesce(started_at,now()),updated_at=now() WHERE mission_id=m.mission_id RETURNING * INTO m;
 INSERT INTO mission_attempts(mission_id,n,worker) VALUES(m.mission_id,m.attempts,p_worker) RETURNING attempt_id INTO aid;
 SELECT * INTO pr FROM mission_projects WHERE project=m.project;
 PERFORM mission_event(m.mission_id,p_worker,'started',jsonb_build_object('attempt',m.attempts,'lease_seconds',p_lease_seconds));
 RETURN jsonb_build_object('mission',to_jsonb(m),'attempt_id',aid,'attempt_n',m.attempts,'repo',pr.repo);
END $$;

DROP FUNCTION IF EXISTS launch_control.mision_latido(bigint,text,integer,integer);
CREATE OR REPLACE FUNCTION launch_control.mision_latido(p_id bigint,p_worker text,p_attempt_n integer,p_lease_seconds integer DEFAULT 120) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = launch_control, pg_temp AS $$ DECLARE m missions%ROWTYPE; why text; budget_hit boolean;
BEGIN SELECT * INTO m FROM missions WHERE mission_id=p_id FOR UPDATE;
 IF FOUND AND p_attempt_n IS DISTINCT FROM m.attempts THEN RAISE EXCEPTION 'asignación perdida'; END IF;
 IF NOT FOUND OR p_worker IS NULL OR btrim(p_worker)='' OR m.status<>'running' OR m.lease_owner<>p_worker THEN RAISE EXCEPTION 'lease/worker inválido'; END IF;
 IF p_lease_seconds NOT BETWEEN 1 AND 3600 THEN RAISE EXCEPTION 'lease inválido'; END IF;
 SELECT EXISTS(SELECT 1 FROM budgets WHERE project=m.project AND auto_stop AND token_cap>0 AND tokens_used>=token_cap) INTO budget_hit;
 IF m.cancel_requested THEN why:='cancel';
 ELSIF EXISTS(SELECT 1 FROM flags WHERE kill AND (scope='global' OR scope='project:'||m.project)) THEN why:='kill';
 ELSIF budget_hit THEN why:='budget';
 ELSE UPDATE missions SET lease_until=now()+make_interval(secs=>p_lease_seconds),updated_at=now() WHERE mission_id=p_id; END IF;
 RETURN jsonb_build_object('cancel',why IS NOT NULL,'reason',why);
END $$;

DROP FUNCTION IF EXISTS launch_control.mision_terminar(bigint,text,integer,text,integer,text,text,text);
CREATE OR REPLACE FUNCTION launch_control.mision_terminar(p_id bigint,p_worker text,p_attempt_n integer,p_outcome text,p_exit_code integer,p_report text,p_log_tail text,p_diagnosis text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = launch_control, pg_temp AS $$ DECLARE m missions%ROWTYPE; ns text; why text; budget_hit boolean; elapsed integer;
BEGIN SELECT * INTO m FROM missions WHERE mission_id=p_id FOR UPDATE;
 IF FOUND AND p_attempt_n IS DISTINCT FROM m.attempts THEN RAISE EXCEPTION 'asignación perdida'; END IF;
 IF NOT FOUND OR p_worker IS NULL OR btrim(p_worker)='' OR m.status<>'running' OR m.lease_owner<>p_worker THEN RAISE EXCEPTION 'misión/worker inválido'; END IF;
 IF p_outcome IS NULL OR p_outcome NOT IN ('ok','error','timeout','cancelled','blocked') THEN RAISE EXCEPTION 'outcome inválido'; END IF;
 SELECT EXISTS(SELECT 1 FROM budgets WHERE project=m.project AND auto_stop AND token_cap>0 AND tokens_used>=token_cap) INTO budget_hit;
 IF EXISTS(SELECT 1 FROM flags WHERE kill AND (scope='global' OR scope='project:'||m.project)) THEN why:='kill';
 ELSIF budget_hit THEN why:='budget'; END IF;
 elapsed:=greatest(0,ceil(extract(epoch FROM (now()-(SELECT started_at FROM mission_attempts WHERE mission_id=p_id AND n=m.attempts)))/60.0)::integer);
 INSERT INTO budgets(project,token_cap,tokens_used,auto_stop) VALUES(m.project,0,elapsed,false)
 ON CONFLICT(project) DO UPDATE SET tokens_used=budgets.tokens_used+EXCLUDED.tokens_used;
 IF why IS NOT NULL OR p_outcome='blocked' THEN ns:='blocked';
 ELSIF m.cancel_requested OR p_outcome='cancelled' THEN ns:='cancelled'; ELSIF p_outcome='ok' THEN ns:='review';
 ELSIF (SELECT count(*) FROM mission_attempts WHERE mission_id=p_id AND n<m.attempts AND outcome IS DISTINCT FROM 'blocked')+1<m.max_attempts THEN ns:='queued'; ELSE ns:='failed'; END IF;
 UPDATE mission_attempts SET ended_at=now(),exit_code=p_exit_code,outcome=CASE WHEN why IS NOT NULL OR p_outcome='blocked' THEN 'blocked' WHEN m.cancel_requested THEN 'cancelled' ELSE p_outcome END,diagnosis=CASE WHEN why IS NOT NULL THEN 'detenido por '||why ELSE p_diagnosis END,log_tail=p_log_tail WHERE mission_id=p_id AND n=m.attempts;
 UPDATE missions SET status=ns,lease_owner=NULL,lease_until=NULL,cancel_requested=false,report=p_report,result_summary=CASE WHEN why IS NOT NULL THEN 'detenido por '||why ELSE p_diagnosis END,updated_at=now(),ended_at=CASE WHEN ns IN ('review','failed','cancelled','blocked') THEN now() ELSE NULL END WHERE mission_id=p_id;
 IF ns IN ('failed','blocked') THEN INSERT INTO alerts(at,severity,fleet_id,kind,message,delivered,acked) VALUES(now(),'error',NULL,CASE WHEN ns='blocked' THEN 'mission_blocked' ELSE 'mission_failed' END,'Misión '||p_id||' '||coalesce(why,p_diagnosis,''),false,false); END IF;
 PERFORM mission_event(p_id,p_worker,'finished',jsonb_build_object('outcome',p_outcome,'status',ns,'reason',why)); RETURN mision_estado(p_id,true);
END $$;

CREATE OR REPLACE FUNCTION launch_control.misiones_recuperar() RETURNS integer
LANGUAGE plpgsql SECURITY DEFINER SET search_path = launch_control, pg_temp AS $$ DECLARE m missions%ROWTYPE; ns text; nrec integer:=0;
BEGIN FOR m IN SELECT * FROM missions WHERE status='running' AND lease_until<now() FOR UPDATE LOOP
 UPDATE mission_attempts SET ended_at=now(),outcome='lost',diagnosis='lease vencido' WHERE mission_id=m.mission_id AND n=m.attempts AND ended_at IS NULL;
 ns:=CASE WHEN (SELECT count(*) FROM mission_attempts WHERE mission_id=m.mission_id AND outcome IS DISTINCT FROM 'blocked')<m.max_attempts THEN 'queued' ELSE 'failed' END;
 INSERT INTO budgets(project,token_cap,tokens_used,auto_stop) VALUES(m.project,0,greatest(0,ceil(extract(epoch FROM (now()-(SELECT started_at FROM mission_attempts WHERE mission_id=m.mission_id AND n=m.attempts)))/60.0)::integer),false) ON CONFLICT(project) DO UPDATE SET tokens_used=budgets.tokens_used+EXCLUDED.tokens_used;
 UPDATE missions SET status=ns,lease_owner=NULL,lease_until=NULL,updated_at=now(),ended_at=CASE WHEN ns='failed' THEN now() ELSE NULL END,result_summary='lease vencido' WHERE mission_id=m.mission_id;
 IF ns='failed' THEN INSERT INTO alerts(at,severity,fleet_id,kind,message,delivered,acked) VALUES(now(),'error',NULL,'mission_lost','Misión '||m.mission_id||' agotó intentos tras lease vencido',false,false); END IF;
 PERFORM mission_event(m.mission_id,'dispatcher','lease_lost',jsonb_build_object('status',ns)); nrec:=nrec+1;
 END LOOP; RETURN nrec; END $$;

-- Las tablas nuevas solo se consultan directamente por su dueño; los operadores
-- usan las funciones SECURITY DEFINER anteriores.
ALTER TABLE launch_control.mission_projects ENABLE ROW LEVEL SECURITY;
ALTER TABLE launch_control.missions ENABLE ROW LEVEL SECURITY;
ALTER TABLE launch_control.mission_attempts ENABLE ROW LEVEL SECURITY;
ALTER TABLE launch_control.mission_events ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON FUNCTION launch_control.mission_event(bigint,text,text,jsonb) FROM PUBLIC;
REVOKE ALL ON FUNCTION launch_control.mision_crear(text,text,text,text,text,integer,integer,integer,text,boolean,text) FROM PUBLIC;
REVOKE ALL ON FUNCTION launch_control.mision_estado(bigint,boolean) FROM PUBLIC;
REVOKE ALL ON FUNCTION launch_control.misiones_listar(text,text,integer) FROM PUBLIC;
REVOKE ALL ON FUNCTION launch_control.mision_cancelar(bigint,text) FROM PUBLIC;
REVOKE ALL ON FUNCTION launch_control.mision_reintentar(bigint,text,text) FROM PUBLIC;
REVOKE ALL ON FUNCTION launch_control.mision_aprobar(bigint,text) FROM PUBLIC;
REVOKE ALL ON FUNCTION launch_control.mision_rechazar(bigint,text,text) FROM PUBLIC;
REVOKE ALL ON FUNCTION launch_control.mision_tomar(text,integer) FROM PUBLIC;
REVOKE ALL ON FUNCTION launch_control.mision_latido(bigint,text,integer,integer) FROM PUBLIC;
REVOKE ALL ON FUNCTION launch_control.mision_terminar(bigint,text,integer,text,integer,text,text,text) FROM PUBLIC;
REVOKE ALL ON FUNCTION launch_control.misiones_recuperar() FROM PUBLIC;

DO $$
DECLARE sig text;
BEGIN
  FOREACH sig IN ARRAY ARRAY[
    'launch_control.mission_event(bigint,text,text,jsonb)',
    'launch_control.mision_crear(text,text,text,text,text,integer,integer,integer,text,boolean,text)',
    'launch_control.mision_estado(bigint,boolean)',
    'launch_control.misiones_listar(text,text,integer)',
    'launch_control.mision_cancelar(bigint,text)',
    'launch_control.mision_reintentar(bigint,text,text)',
    'launch_control.mision_aprobar(bigint,text)',
    'launch_control.mision_rechazar(bigint,text,text)',
    'launch_control.mision_tomar(text,integer)',
    'launch_control.mision_latido(bigint,text,integer,integer)',
    'launch_control.mision_terminar(bigint,text,integer,text,integer,text,text,text)',
    'launch_control.misiones_recuperar()'
  ] LOOP
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname='anon') THEN EXECUTE format('REVOKE ALL ON FUNCTION %s FROM anon',sig); END IF;
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname='authenticated') THEN EXECUTE format('REVOKE ALL ON FUNCTION %s FROM authenticated',sig); END IF;
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname='lc_agent') THEN EXECUTE format('GRANT EXECUTE ON FUNCTION %s TO lc_agent',sig); END IF;
  END LOOP;
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname='lc_agent') THEN
    GRANT SELECT ON launch_control.mission_projects, launch_control.missions,
      launch_control.mission_attempts, launch_control.mission_events TO lc_agent;
  END IF;
END $$;
