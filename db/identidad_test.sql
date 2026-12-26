-- Ejecutar en base aislada después de schema_base.sql, missions.sql y identidad.sql.
INSERT INTO launch_control.mission_projects(project,enabled,max_parallel,default_network)
VALUES('identity-test',true,1,false) ON CONFLICT(project) DO UPDATE SET enabled=true,max_parallel=1;
DO $$ DECLARE tok text; tok2 text; tok3 text; victim_tok text; x jsonb; mid bigint; tries integer; before_audit integer;
BEGIN
 tok:=launch_control.operador_alta('chatgpt','assistant','fixture');
 victim_tok:=launch_control.operador_alta('victim','assistant','fixture');
 PERFORM set_config('launch_control.operator_token',tok,true);
 PERFORM launch_control.identidad_modo('warn');
 IF launch_control.operador_actual()<>'chatgpt' THEN RAISE EXCEPTION 'token válido no resolvió operador'; END IF;
 -- Una identidad validada prevalece sobre el nombre declarado.
 x:=launch_control.mision_crear('identity-test','suplantación','p','claude'); mid:=(x->>'mission_id')::bigint;
 IF (x->>'requested_by')<>'chatgpt' THEN RAISE EXCEPTION 'declaración suplantada'; END IF;
 IF NOT EXISTS(SELECT 1 FROM launch_control.mission_events WHERE mission_id=mid AND detail#>>'{identity,declared_identity}'='claude' AND detail#>>'{identity,authenticated_identity}'='chatgpt') THEN RAISE EXCEPTION 'auditoría de identidad incompleta'; END IF;
 -- Sin token no cambia identidad ni produce bloqueos.
 PERFORM launch_control.identidad_modo('off');
 PERFORM set_config('launch_control.operator_token','',true);
 FOR tries IN 1..3 LOOP PERFORM launch_control.mision_crear('identity-test','sin token off','p','chatgpt'); END LOOP;
 PERFORM launch_control.identidad_modo('warn');
 FOR tries IN 1..6 LOOP PERFORM launch_control.mision_crear('identity-test','sin token','p','chatgpt'); END LOOP;
 -- Un token inválido con el nombre de otro operador no lo bloquea ni cambia su estado.
 PERFORM set_config('launch_control.operator_token','invalid-secret-value',true);
 FOR tries IN 1..20 LOOP PERFORM launch_control.mision_crear('identity-test','token inválido','p','victim'); END LOOP;
 IF launch_control.operador_actual() IS NOT NULL OR NOT EXISTS(SELECT 1 FROM launch_control.operators WHERE operator='victim' AND enabled AND token_hash=encode(sha256(convert_to(victim_tok,'UTF8')),'hex')) THEN RAISE EXCEPTION 'token inválido alteró estado o resolvió identidad'; END IF;
 PERFORM set_config('launch_control.operator_token',victim_tok,true);
 IF launch_control.operador_actual()<>'victim' THEN RAISE EXCEPTION '20 intentos inválidos impidieron autenticación legítima'; END IF;
 -- El diagnóstico audita el nombre declarado como no confiable, sin token ni hash.
 PERFORM set_config('launch_control.operator_token','diagnostic-secret-never-store',true);
 SELECT count(*) INTO before_audit FROM launch_control.audit WHERE action='identity.invalid_token';
 x:=launch_control.operador_verificar('victim');
 IF x->>'ok'<>'false' OR x->'operator'<>'null'::jsonb THEN RAISE EXCEPTION 'operador_verificar no rechazó token inválido'; END IF;
 IF (SELECT count(*) FROM launch_control.audit WHERE action='identity.invalid_token')<>before_audit+1 THEN RAISE EXCEPTION 'operador_verificar no auditó'; END IF;
 IF EXISTS(SELECT 1 FROM launch_control.audit WHERE action='identity.invalid_token' AND (detail::text LIKE '%diagnostic-secret-never-store%' OR detail::text LIKE '%'||encode(sha256(convert_to('diagnostic-secret-never-store','UTF8')),'hex')||'%')) THEN RAISE EXCEPTION 'auditoría expone token o hash'; END IF;
 tok2:=launch_control.operador_rotar('chatgpt');
 IF tok2=tok OR (SELECT token_hash FROM launch_control.operators WHERE operator='chatgpt')=tok2 THEN RAISE EXCEPTION 'rotación insegura'; END IF;
 PERFORM set_config('launch_control.operator_token',tok,true); IF launch_control.operador_actual() IS NOT NULL THEN RAISE EXCEPTION 'token anterior válido'; END IF;
 PERFORM set_config('launch_control.operator_token',tok2,true); IF launch_control.operador_actual()<>'chatgpt' THEN RAISE EXCEPTION 'token rotado inválido'; END IF;
 IF EXISTS(SELECT 1 FROM launch_control.operadores_listar() o WHERE to_jsonb(o) ? 'token_hash') THEN RAISE EXCEPTION 'listado expone token_hash'; END IF;
 -- En modo on el rechazo real sigue siendo una excepción SQL.
 PERFORM launch_control.identidad_modo('on');
 PERFORM set_config('launch_control.operator_token','invalid-secret-value',true);
 BEGIN
   PERFORM launch_control.mision_crear('identity-test','invalid','p','chatgpt');
   RAISE EXCEPTION 'modo on aceptó token inválido';
 EXCEPTION WHEN raise_exception THEN
   IF SQLERRM='modo on aceptó token inválido' THEN RAISE; END IF;
   IF SQLERRM<>'identidad requerida' THEN RAISE; END IF;
 END;
 BEGIN PERFORM launch_control.mision_cancelar(mid,'chatgpt'); RAISE EXCEPTION 'cancelar aceptó token inválido';
 EXCEPTION WHEN raise_exception THEN IF SQLERRM='cancelar aceptó token inválido' THEN RAISE; END IF; IF SQLERRM<>'identidad requerida' THEN RAISE; END IF; END;
 BEGIN PERFORM launch_control.mision_reintentar(mid,'chatgpt'); RAISE EXCEPTION 'reintentar aceptó token inválido';
 EXCEPTION WHEN raise_exception THEN IF SQLERRM='reintentar aceptó token inválido' THEN RAISE; END IF; IF SQLERRM<>'identidad requerida' THEN RAISE; END IF; END;
 BEGIN PERFORM launch_control.mision_aprobar(mid,'chatgpt'); RAISE EXCEPTION 'aprobar aceptó token inválido';
 EXCEPTION WHEN raise_exception THEN IF SQLERRM='aprobar aceptó token inválido' THEN RAISE; END IF; IF SQLERRM<>'identidad requerida' THEN RAISE; END IF; END;
 BEGIN PERFORM launch_control.mision_rechazar(mid,'chatgpt','no'); RAISE EXCEPTION 'rechazar aceptó token inválido';
 EXCEPTION WHEN raise_exception THEN IF SQLERRM='rechazar aceptó token inválido' THEN RAISE; END IF; IF SQLERRM<>'identidad requerida' THEN RAISE; END IF; END;
 -- Una llamada sin identidad tampoco puede sacar la misión ajena mediante idempotencia.
 PERFORM set_config('launch_control.operator_token','',true);
 BEGIN
   PERFORM launch_control.mision_crear('identity-test','no autorizada','p','chatgpt',NULL,5,60,2,'workspace-write',NULL,'identity-owned-key');
   RAISE EXCEPTION 'modo on aceptó llamada sin identidad';
 EXCEPTION WHEN raise_exception THEN
   IF SQLERRM='modo on aceptó llamada sin identidad' THEN RAISE; END IF;
   IF SQLERRM<>'identidad requerida' THEN RAISE; END IF;
 END;
 -- La misma clave de idempotencia no revela una misión de otro operador en modo on.
 tok3:=launch_control.operador_alta('claude','assistant','fixture');
 PERFORM set_config('launch_control.operator_token',tok2,true);
 x:=launch_control.mision_crear('identity-test','propia','p','chatgpt',NULL,5,60,2,'workspace-write',NULL,'identity-owned-key');
 PERFORM set_config('launch_control.operator_token',tok3,true);
 BEGIN
   PERFORM launch_control.mision_crear('identity-test','otra','p','claude',NULL,5,60,2,'workspace-write',NULL,'identity-owned-key');
   RAISE EXCEPTION 'idempotencia reveló misión de otro operador';
 EXCEPTION WHEN raise_exception THEN
   IF SQLERRM='idempotencia reveló misión de otro operador' THEN RAISE; END IF;
   IF SQLERRM<>'identidad requerida' THEN RAISE; END IF;
 END;
 IF NOT EXISTS(SELECT 1 FROM launch_control.audit WHERE action='identity.mode_changed' AND detail->>'to'='on') THEN RAISE EXCEPTION 'cambio de modo no auditado'; END IF;
 PERFORM launch_control.identidad_modo('off');
END $$;
SELECT 'IDENTIDAD: TODAS LAS PRUEBAS OK';
