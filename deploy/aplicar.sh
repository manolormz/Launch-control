#!/usr/bin/env bash
set -euo pipefail
ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
DRY=0 START=0
for arg in "$@"; do case "$arg" in --dry-run) DRY=1;; --arrancar) START=1;; *) echo "Opción desconocida: $arg" >&2; exit 2;; esac; done
ENV_FILE=/etc/launch-control/store.env
DB_SCHEMA=$ROOT/db/missions.sql
BIN_SRC=$ROOT/bin/lc-missions
UNIT_SRC=$ROOT/systemd/lc-missions.service
BROKER_SRC=$ROOT/bin/lc-mission-exec
CLIENT_SRC=$ROOT/bin/lc-mission-client
AGENT_SRC=$ROOT/bin/lc-mission-agent
CODEX_SRC=/home/atalaya/.local/bin/codex
BIN_DST=/opt/launch-control/bin/lc-missions
UNIT_DST=/etc/systemd/system/lc-missions.service
BROKER_DST=/opt/launch-control/bin/lc-mission-exec
CLIENT_DST=/opt/launch-control/bin/lc-mission-client
AGENT_DST=/usr/local/libexec/lc-mission-agent
CODEX_DST=/usr/local/libexec/lc-mission/codex
need=(psql pg_dump install systemctl)
for x in "${need[@]}"; do command -v "$x" >/dev/null || { echo "Falta prerequisito: $x" >&2; exit 1; }; done
[[ -r "$DB_SCHEMA" && -r "$BIN_SRC" && -r "$UNIT_SRC" && -r "$BROKER_SRC" && -r "$CLIENT_SRC" && -r "$AGENT_SRC" ]] || { echo 'Faltan archivos de instalación' >&2; exit 1; }
[[ -x "$CODEX_SRC" ]] || { echo 'Codex no está instalado en la ruta esperada' >&2; exit 1; }
if (( DRY )); then
  echo "DRY-RUN: validar prerequisitos; leer $ENV_FILE sin mostrarlo; respaldar esquema launch_control y archivos destino; aplicar $DB_SCHEMA; instalar despachador, broker socket-activated y unidades; preparar /var/lib/lc-mission/work modo 700; sembrar lab; daemon-reload; arrancar=$START"
  exit 0
fi
[[ -r "$ENV_FILE" ]] || { echo "No se puede leer $ENV_FILE" >&2; exit 1; }
set -a; source "$ENV_FILE"; set +a
[[ -n "${STORE_URL:-}" ]] || { echo 'STORE_URL no está configurada' >&2; exit 1; }
STAMP=$(date -u +%Y%m%dT%H%M%SZ)
BACKUP=/var/backups/launch-control/$STAMP
install -d -m 0700 "$BACKUP/files"
pg_dump --schema-only --schema=launch_control "$STORE_URL" > "$BACKUP/launch_control.sql"
for f in "$BIN_DST" "$UNIT_DST" "$BROKER_DST" "$CLIENT_DST" "$AGENT_DST" "$CODEX_DST" /etc/systemd/system/lc-mission-broker.socket /etc/systemd/system/lc-mission-broker@.service; do if [[ -e "$f" ]]; then cp -a "$f" "$BACKUP/files/$(basename "$f")"; fi; done
psql "$STORE_URL" -X -v ON_ERROR_STOP=1 --single-transaction -f "$DB_SCHEMA"
psql "$STORE_URL" -X -v ON_ERROR_STOP=1 --single-transaction -c "INSERT INTO launch_control.mission_projects(project,repo,enabled,max_parallel,default_network,notes) VALUES ('lab',NULL,true,2,false,'Laboratorio sin repositorio') ON CONFLICT(project) DO NOTHING;"
install -D -m 0755 "$BIN_SRC" "$BIN_DST"
install -D -m 0644 "$UNIT_SRC" "$UNIT_DST"
install -D -m 0755 "$BROKER_SRC" "$BROKER_DST"
install -D -m 0755 "$CLIENT_SRC" "$CLIENT_DST"
install -D -m 0755 "$AGENT_SRC" "$AGENT_DST"
# Codex necesita su paquete completo (codex-code-mode-host, codex-exec-server), no solo el binario.
rm -rf /usr/local/libexec/lc-mission-pkg
cp -aL "$(dirname "$(dirname "$(readlink -f "$CODEX_SRC")")")" /usr/local/libexec/lc-mission-pkg
chown -R root:root /usr/local/libexec/lc-mission-pkg; chmod -R go+rX,go-w /usr/local/libexec/lc-mission-pkg
install -d -m 0700 /var/lib/private /var/lib/private/lc-mission-run
install -D -m 0644 "$ROOT/systemd/lc-mission-broker.socket" /etc/systemd/system/lc-mission-broker.socket
install -D -m 0644 "$ROOT/systemd/lc-mission-broker@.service" /etc/systemd/system/lc-mission-broker@.service
install -d -o lc-mission -g lc-mission -m 0700 /var/lib/lc-mission/work
systemctl daemon-reload
systemctl enable --now lc-mission-broker.socket
if (( START )); then systemctl enable --now lc-missions.service; else echo 'Broker instalado; lc-missions queda detenido y deshabilitado. Use --arrancar solo tras aprobación operativa.'; fi
echo "Respaldo: $BACKUP"
