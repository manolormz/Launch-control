#!/usr/bin/env bash
set -euo pipefail
DRY=0 DELETE=0
for arg in "$@"; do case "$arg" in --dry-run) DRY=1;; --borrar-datos) DELETE=1;; *) echo "Opción desconocida: $arg" >&2; exit 2;; esac; done
for x in systemctl psql; do command -v "$x" >/dev/null || { echo "Falta prerequisito: $x" >&2; exit 1; }; done
ENV_FILE=/etc/launch-control/store.env
if (( DRY )); then echo "DRY-RUN: detener y deshabilitar lc-missions y lc-mission-broker.socket; borrar binarios y unidades; borrar datos=$DELETE (solo tablas y funciones del motor)"; exit 0; fi
systemctl disable --now lc-missions.service || true
systemctl disable --now lc-mission-broker.socket || true
rm -f /opt/launch-control/bin/lc-missions /opt/launch-control/bin/lc-mission-exec /opt/launch-control/bin/lc-mission-client /usr/local/libexec/lc-mission-agent /usr/local/libexec/lc-mission/codex \
 /etc/systemd/system/lc-missions.service /etc/systemd/system/lc-mission-broker.socket /etc/systemd/system/lc-mission-broker@.service
systemctl daemon-reload
if (( DELETE )); then
 [[ -r "$ENV_FILE" ]] || { echo "No se puede leer $ENV_FILE" >&2; exit 1; }
 set -a; source "$ENV_FILE"; set +a
 [[ -n "${STORE_URL:-}" ]] || { echo 'STORE_URL no está configurada' >&2; exit 1; }
 psql "$STORE_URL" -X -v ON_ERROR_STOP=1 --single-transaction <<'SQL'
DROP FUNCTION IF EXISTS launch_control.mision_terminar(bigint,text,integer,text,integer,text,text,text);
DROP FUNCTION IF EXISTS launch_control.mision_latido(bigint,text,integer,integer);
DROP FUNCTION IF EXISTS launch_control.mision_tomar(text,integer);
DROP FUNCTION IF EXISTS launch_control.misiones_recuperar();
DROP FUNCTION IF EXISTS launch_control.mision_rechazar(bigint,text,text);
DROP FUNCTION IF EXISTS launch_control.mision_aprobar(bigint,text);
DROP FUNCTION IF EXISTS launch_control.mision_reintentar(bigint,text,text);
DROP FUNCTION IF EXISTS launch_control.mision_cancelar(bigint,text);
DROP FUNCTION IF EXISTS launch_control.misiones_listar(text,text,integer);
DROP FUNCTION IF EXISTS launch_control.mision_estado(bigint,boolean);
DROP FUNCTION IF EXISTS launch_control.mision_crear(text,text,text,text,text,integer,integer,integer,text,boolean,text);
DROP FUNCTION IF EXISTS launch_control.mission_event(bigint,text,text,jsonb);
DROP TABLE IF EXISTS launch_control.mission_events, launch_control.mission_attempts, launch_control.missions, launch_control.mission_projects;
SQL
else echo 'Servicio retirado; datos conservados.'; fi
