#!/usr/bin/env bash
set -euo pipefail
DRY=0 SMOKE=0
for arg in "$@"; do case "$arg" in --dry-run) DRY=1;; --humo) SMOKE=1;; *) echo "Opción desconocida: $arg" >&2; exit 2;; esac; done
ENV_FILE=/etc/launch-control/store.env
for x in psql systemctl; do command -v "$x" >/dev/null || { echo "Falta prerequisito: $x" >&2; exit 1; }; done
if (( DRY )); then echo "DRY-RUN: leer $ENV_FILE sin imprimirlo; revisar tablas, funciones, has_function_privilege, servicio y latido; humo=$SMOKE en lab hasta review"; exit 0; fi
[[ -r "$ENV_FILE" ]] || { echo "No se puede leer $ENV_FILE" >&2; exit 1; }
set -a; source "$ENV_FILE"; set +a
[[ -n "${STORE_URL:-}" ]] || { echo 'STORE_URL no está configurada' >&2; exit 1; }
psql "$STORE_URL" -X -v ON_ERROR_STOP=1 -c "DO \$\$ BEGIN IF to_regclass('launch_control.mission_projects') IS NULL OR to_regclass('launch_control.missions') IS NULL OR to_regclass('launch_control.mission_attempts') IS NULL OR to_regclass('launch_control.mission_events') IS NULL THEN RAISE EXCEPTION 'faltan tablas del motor'; END IF; IF NOT has_function_privilege(current_user,'launch_control.mision_crear(text,text,text,text,text,integer,integer,integer,text,boolean,text)','EXECUTE') THEN RAISE EXCEPTION 'sin permiso EXECUTE para mision_crear'; END IF; END \$\$; SELECT p.proname,has_function_privilege(current_user,p.oid,'EXECUTE') AS execute FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace WHERE n.nspname='launch_control' AND p.proname LIKE 'mision%';"
systemctl is-active --quiet lc-missions.service || { echo 'Servicio lc-missions no está activo' >&2; exit 1; }
psql "$STORE_URL" -X -v ON_ERROR_STOP=1 -c "SELECT count(*) AS latidos_recientes FROM launch_control.mission_events WHERE actor LIKE 'lc-missions-%' AND kind IN ('started','finished') AND at > now()-interval '10 minutes';"
if (( SMOKE )); then
  MID=$(psql "$STORE_URL" -X -qAt -v ON_ERROR_STOP=1 -c "SELECT (launch_control.mision_crear('lab','Humo de despliegue','Verifica que el despachador ejecuta esta misión de laboratorio.','deploy:verificar',NULL,1,5,1,'workspace-write',false,'deploy-smoke-'||clock_timestamp())::jsonb->>'mission_id');")
  for _ in {1..120}; do STATUS=$(psql "$STORE_URL" -X -qAt -v ON_ERROR_STOP=1 -c "SELECT status FROM launch_control.missions WHERE mission_id=$MID"); [[ "$STATUS" == review ]] && { echo "Humo $MID llegó a review"; exit 0; }; [[ "$STATUS" == failed || "$STATUS" == blocked ]] && { echo "Humo $MID terminó en $STATUS" >&2; exit 1; }; sleep 2; done
  echo "Timeout esperando review para humo $MID" >&2; exit 1
fi
