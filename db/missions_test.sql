-- Run in an isolated disposable database after missions.sql.
INSERT INTO launch_control.fleets(fleet_id,project,mission_ref,desired_n,max_n,enabled,notes,updated_at,health_cap,breaker_reason,breaker_at)
VALUES('test-fleet','alpha',NULL,0,1,true,NULL,now(),NULL,NULL,NULL) ON CONFLICT(fleet_id) DO NOTHING;
INSERT INTO launch_control.flags(scope,kill,pause,set_by,reason,set_at) VALUES('global',false,false,'test',NULL,now()),('project:alpha',false,false,'test',NULL,now()) ON CONFLICT(scope) DO UPDATE SET kill=false,pause=false;
INSERT INTO launch_control.budgets(project,token_cap,tokens_used,window_start,auto_stop) VALUES('alpha',100,0,now(),false) ON CONFLICT(project) DO UPDATE SET token_cap=100,tokens_used=0,auto_stop=false;
INSERT INTO launch_control.mission_projects(project,repo,enabled,max_parallel,default_network,notes) VALUES ('alpha',NULL,true,1,false,'fixture'),('beta',NULL,true,2,false,'fixture') ON CONFLICT(project) DO UPDATE SET enabled=true,max_parallel=EXCLUDED.max_parallel;

DO $$ DECLARE a bigint; b bigint; c bigint; x jsonb; got jsonb; n integer; oldn integer;
BEGIN
 x:=launch_control.mision_crear('alpha','idempotent','prompt','alice',NULL,5,60,2,'workspace-write',NULL,'same-key'); a:=(x->>'mission_id')::bigint;
 x:=launch_control.mision_crear('alpha','ignored','different prompt','alice',NULL,5,60,2,'workspace-write',NULL,'same-key');
 IF (x->>'mission_id')::bigint<>a THEN RAISE EXCEPTION 'idempotencia falló'; END IF;
 IF (launch_control.mision_estado(a)->'mission') ? 'prompt' THEN RAISE EXCEPTION 'estado expone prompt'; END IF;
 PERFORM launch_control.mision_estado(a,true); PERFORM launch_control.misiones_listar(NULL,NULL,50); PERFORM launch_control.misiones_listar('alpha','queued',1);
 PERFORM launch_control.mision_cancelar(a,'alice');
 -- Limits: invalid inputs and list range must raise.
 BEGIN PERFORM launch_control.mision_crear('alpha','x',repeat('x',20001),'alice'); RAISE EXCEPTION 'faltó límite prompt'; EXCEPTION WHEN raise_exception THEN IF SQLERRM='faltó límite prompt' THEN RAISE; END IF; END;
 BEGIN PERFORM launch_control.mision_crear('alpha','x','p','alice',NULL,10,60,2); RAISE EXCEPTION 'faltó límite priority'; EXCEPTION WHEN raise_exception THEN IF SQLERRM='faltó límite priority' THEN RAISE; END IF; END;
 BEGIN PERFORM launch_control.mision_crear('alpha','x','p','alice',NULL,5,4,2); RAISE EXCEPTION 'faltó límite max_minutes'; EXCEPTION WHEN raise_exception THEN IF SQLERRM='faltó límite max_minutes' THEN RAISE; END IF; END;
 BEGIN PERFORM launch_control.mision_crear('alpha','x','p','alice',NULL,5,60,5); RAISE EXCEPTION 'faltó límite max_attempts'; EXCEPTION WHEN raise_exception THEN IF SQLERRM='faltó límite max_attempts' THEN RAISE; END IF; END;
 BEGIN PERFORM launch_control.misiones_listar(NULL,NULL,201); RAISE EXCEPTION 'faltó límite listar'; EXCEPTION WHEN raise_exception THEN IF SQLERRM='faltó límite listar' THEN RAISE; END IF; END;
 -- cancel while queued
 x:=launch_control.mision_crear('alpha','queue cancel','p','alice'); b:=(x->>'mission_id')::bigint; PERFORM launch_control.mision_cancelar(b,'alice');
 IF (launch_control.mision_estado(b)->'mission'->>'status')<>'cancelled' THEN RAISE EXCEPTION 'cancel queued'; END IF;
 -- max_parallel and a normal successful run to review
 x:=launch_control.mision_crear('alpha','run','p','alice'); b:=(x->>'mission_id')::bigint;
 x:=launch_control.mision_tomar('worker',60); IF (x->'mission'->>'mission_id')::bigint<>b THEN RAISE EXCEPTION 'take failed'; END IF;
 IF (x->'mission'->>'prompt')<>'p' OR (x->>'attempt_n')::integer<>1 OR x->>'repo' IS NOT NULL OR (x->>'attempt_id') IS NULL THEN RAISE EXCEPTION 'take envelope incomplete'; END IF;
 x:=launch_control.mision_crear('alpha','parallel blocked','p','bob'); c:=(x->>'mission_id')::bigint;
 IF launch_control.mision_tomar('worker2',60) IS NOT NULL THEN RAISE EXCEPTION 'max_parallel ignored'; END IF;
 IF (launch_control.mision_latido(b,'worker',1,60)->>'cancel')::boolean THEN RAISE EXCEPTION 'unexpected cancel bit'; END IF;
 PERFORM launch_control.mision_terminar(b,'worker',1,'ok',0,'report','tail','done');
 BEGIN PERFORM launch_control.mision_aprobar(b,'alice'); RAISE EXCEPTION 'self approval accepted'; EXCEPTION WHEN raise_exception THEN IF SQLERRM='self approval accepted' THEN RAISE; END IF; END;
 PERFORM launch_control.mision_aprobar(b,'reviewer');
 -- reject, invalid transitions
 x:=launch_control.mision_crear('beta','reject','p','alice',NULL,9,60,2); b:=(x->>'mission_id')::bigint;
 x:=launch_control.mision_tomar('w',60); b:=(x->'mission'->>'mission_id')::bigint;
 PERFORM launch_control.mision_terminar(b,'w',(x->>'attempt_n')::integer,'ok',0,'r','l','ok'); PERFORM launch_control.mision_rechazar(b,'reviewer','needs changes');
 PERFORM launch_control.mision_cancelar(c,'alice');
 BEGIN PERFORM launch_control.mision_aprobar(b,'reviewer'); RAISE EXCEPTION 'invalid transition accepted'; EXCEPTION WHEN raise_exception THEN IF SQLERRM='invalid transition accepted' THEN RAISE; END IF; END;
 -- project kill and global kill prevent claims
 x:=launch_control.mision_crear('alpha','kill project','p','alice'); b:=(x->>'mission_id')::bigint;
 UPDATE launch_control.flags SET kill=true WHERE scope='project:alpha'; IF launch_control.mision_tomar('wk',60) IS NOT NULL THEN RAISE EXCEPTION 'project kill ignored'; END IF;
 UPDATE launch_control.flags SET kill=false WHERE scope='project:alpha'; UPDATE launch_control.flags SET kill=true WHERE scope='global'; IF launch_control.mision_tomar('wk',60) IS NOT NULL THEN RAISE EXCEPTION 'global kill ignored'; END IF;
 UPDATE launch_control.flags SET kill=false WHERE scope='global';
 -- budget exhaustion
 UPDATE launch_control.budgets SET auto_stop=true,tokens_used=token_cap WHERE project='alpha'; IF launch_control.mision_tomar('wk',60) IS NOT NULL THEN RAISE EXCEPTION 'budget stop ignored'; END IF;
 UPDATE launch_control.budgets SET auto_stop=false,tokens_used=0 WHERE project='alpha';
 UPDATE launch_control.budgets SET auto_stop=true,token_cap=0,tokens_used=0 WHERE project='alpha';
 PERFORM launch_control.mision_crear('alpha','zero cap','p','alice');
 x:=launch_control.mision_tomar('wk',60); IF x IS NULL THEN RAISE EXCEPTION 'zero token cap must not block'; END IF;
 b:=(x->'mission'->>'mission_id')::bigint; PERFORM launch_control.mision_terminar(b,'wk',(x->>'attempt_n')::integer,'error',1,NULL,'tail','reset');
 UPDATE launch_control.budgets SET auto_stop=false,token_cap=100,tokens_used=0 WHERE project='alpha';
 -- lease expiration, recovery, retry with note, cancel running
 x:=launch_control.mision_tomar('wk',60); b:=(x->'mission'->>'mission_id')::bigint; oldn:=(x->>'attempt_n')::integer;
 UPDATE launch_control.missions SET lease_until=now()-interval '1 second' WHERE mission_id=b;
 IF launch_control.misiones_recuperar()<>1 THEN RAISE EXCEPTION 'lease recovery count'; END IF;
 IF (launch_control.mision_estado(b)->'mission'->>'status')<>'queued' THEN RAISE EXCEPTION 'lease recovery did not requeue'; END IF;
 x:=launch_control.mision_tomar('wk',60); b:=(x->'mission'->>'mission_id')::bigint;
 BEGIN PERFORM launch_control.mision_terminar(b,'wk',oldn,'ok',0,'stale','tail','stale'); RAISE EXCEPTION 'stale assignment accepted'; EXCEPTION WHEN raise_exception THEN IF SQLERRM='stale assignment accepted' THEN RAISE; ELSIF SQLERRM<>'asignación perdida' THEN RAISE; END IF; END;
 PERFORM launch_control.mision_terminar(b,'wk',(x->>'attempt_n')::integer,'error',1,NULL,'tail','error after lease recovery');
 IF (launch_control.mision_estado(b)->'mission'->>'status')<>'failed' THEN RAISE EXCEPTION 'expected failure after retry'; END IF;
 PERFORM launch_control.mision_reintentar(b,'operator','please retry');
 IF position('please retry' IN (launch_control.mision_estado(b,true)->'mission'->>'acceptance'))=0 THEN RAISE EXCEPTION 'retry note not stored'; END IF;
 x:=launch_control.mision_tomar('wk',60); b:=(x->'mission'->>'mission_id')::bigint;
 PERFORM launch_control.mision_cancelar(b,'alice'); IF NOT (launch_control.mision_latido(b,'wk',(x->>'attempt_n')::integer,60)->>'cancel')::boolean THEN RAISE EXCEPTION 'cancel running bit'; END IF;
 PERFORM launch_control.mision_terminar(b,'wk',(x->>'attempt_n')::integer,'cancelled',143,NULL,'tail','cancelled');
 -- failed after max attempts + extra manual retry, and alert path
 x:=launch_control.mision_crear('beta','fail twice','p','alice',NULL,9,60,2); b:=(x->>'mission_id')::bigint;
 x:=launch_control.mision_tomar('wk',60); b:=(x->'mission'->>'mission_id')::bigint; PERFORM launch_control.mision_terminar(b,'wk',(x->>'attempt_n')::integer,'error',1,NULL,'tail','bad');
 x:=launch_control.mision_tomar('wk',60); b:=(x->'mission'->>'mission_id')::bigint; PERFORM launch_control.mision_terminar(b,'wk',(x->>'attempt_n')::integer,'error',1,NULL,'tail','bad again');
 PERFORM launch_control.mision_reintentar(b,'operator','one extra');
 x:=launch_control.mision_tomar('wk',60); b:=(x->'mission'->>'mission_id')::bigint; PERFORM launch_control.mision_terminar(b,'wk',(x->>'attempt_n')::integer,'timeout',124,NULL,'tail','timed out');
 IF (launch_control.mision_estado(b)->'mission'->>'status')<>'failed' THEN RAISE EXCEPTION 'failure exhaustion'; END IF;
 IF NOT EXISTS(SELECT 1 FROM launch_control.alerts WHERE kind='mission_failed') THEN RAISE EXCEPTION 'missing failure alert'; END IF;
END $$;
SELECT 'TODAS LAS PRUEBAS OK';
