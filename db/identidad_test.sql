-- Ejecutar en base aislada después de schema_base.sql, missions.sql y identidad.sql.
INSERT INTO launch_control.mission_projects(project,enabled,max_parallel,default_network)
VALUES('identity-test',true,1,false) ON CONFLICT(project) DO UPDATE SET enabled=true,max_parallel=1;
DO $$ DECLARE tok text; tok2 text; x jsonb; mid bigint; tries integer;
BEGIN
 tok:=launch_control.operador_alta('chatgpt','assistant','fixture');
 PERFORM set_config('launch_control.operator_token',tok,true);
 UPDATE launch_control.identity_config SET enforce_identity='warn';
 IF launch_control.operador_actual()<>'chatgpt' THEN RAISE EXCEPTION 'token válido no resolvió operador'; END IF;
 -- Una identidad validada prevalece sobre el nombre declarado.
 x:=launch_control.mision_crear('identity-test','suplantación','p','claude'); mid:=(x->>'mission_id')::bigint;
 IF (x->>'requested_by')<>'chatgpt' THEN RAISE EXCEPTION 'declaración suplantada'; END IF;
 IF NOT EXISTS(SELECT 1 FROM launch_control.mission_events WHERE mission_id=mid AND detail#>>'{identity,declared_identity}'='claude' AND detail#>>'{identity,authenticated_identity}'='chatgpt') THEN RAISE EXCEPTION 'auditoría de identidad incompleta'; END IF;
 -- Identidad inválida bloqueada en on, sin reflejar el token en el error.
 UPDATE launch_control.identity_config SET enforce_identity='on';
 PERFORM set_config('launch_control.operator_token','invalid-secret-value',true);
 x:=launch_control.mision_crear('identity-test','invalid','p','chatgpt'); IF x->>'error'<>'identidad requerida' THEN RAISE EXCEPTION 'token inválido aceptado'; END IF;
 FOR tries IN 1..4 LOOP PERFORM launch_control.mision_crear('identity-test','locked','p','chatgpt'); END LOOP;
 IF NOT EXISTS(SELECT 1 FROM launch_control.operators WHERE operator='chatgpt' AND locked_until>now()) THEN RAISE EXCEPTION 'no aplicó bloqueo temporal'; END IF;
 tok2:=launch_control.operador_rotar('chatgpt');
 IF tok2=tok OR (SELECT token_hash FROM launch_control.operators WHERE operator='chatgpt')=tok2 THEN RAISE EXCEPTION 'rotación insegura'; END IF;
 PERFORM set_config('launch_control.operator_token',tok,true); IF launch_control.operador_actual() IS NOT NULL THEN RAISE EXCEPTION 'token anterior válido'; END IF;
 PERFORM set_config('launch_control.operator_token',tok2,true); IF launch_control.operador_actual()<>'chatgpt' THEN RAISE EXCEPTION 'token rotado inválido'; END IF;
 UPDATE launch_control.operators SET enabled=false WHERE operator='chatgpt';
 IF launch_control.operador_actual() IS NOT NULL THEN RAISE EXCEPTION 'operador deshabilitado reconocido'; END IF;
 UPDATE launch_control.operators SET enabled=true WHERE operator='chatgpt';
 -- off mantiene texto libre; warn lo acepta y lo marca no verificado; on lo rechaza.
 UPDATE launch_control.identity_config SET enforce_identity='off'; PERFORM set_config('launch_control.operator_token','',true);
 x:=launch_control.mision_crear('identity-test','off','p','legacy'); IF (x->>'requested_by')<>'legacy' THEN RAISE EXCEPTION 'modo off incompatible'; END IF;
 UPDATE launch_control.identity_config SET enforce_identity='warn';
 x:=launch_control.mision_crear('identity-test','warn','p','legacy'); mid:=(x->>'mission_id')::bigint;
 IF (x->>'requested_by')<>'legacy' OR NOT EXISTS(SELECT 1 FROM launch_control.mission_events WHERE mission_id=mid AND detail->>'identity_unverified'='true') THEN RAISE EXCEPTION 'modo warn no auditado'; END IF;
 UPDATE launch_control.identity_config SET enforce_identity='on';
 x:=launch_control.mision_crear('identity-test','on','p','legacy'); IF x->>'error'<>'identidad requerida' THEN RAISE EXCEPTION 'modo on aceptó anónimo'; END IF;
 -- La identidad autenticada controla el bloqueo de auto aprobación.
 PERFORM set_config('launch_control.operator_token',tok2,true);
 x:=launch_control.mision_crear('identity-test','review me','p','different'); mid:=(x->>'mission_id')::bigint;
 UPDATE launch_control.missions SET status='review' WHERE mission_id=mid;
 BEGIN PERFORM launch_control.mision_aprobar(mid,'different'); RAISE EXCEPTION 'auto aprobación aceptada'; EXCEPTION WHEN raise_exception THEN IF SQLERRM='auto aprobación aceptada' THEN RAISE; END IF; END;
END $$;
SELECT 'IDENTIDAD: TODAS LAS PRUEBAS OK';
