#!/bin/sh
set -eu

START=0
DRY=1
for arg in "$@"; do
  case "$arg" in
    --dry-run) DRY=1 ;;
    --aplicar) DRY=0 ;;
    --arrancar) START=1 ;;
    *) echo "uso: $0 [--dry-run|--aplicar] [--arrancar]" >&2; exit 2 ;;
  esac
done

run() {
  if [ "$DRY" -eq 1 ]; then printf '+ '; printf '%s ' "$@"; printf '\n'; else "$@"; fi
}

ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
if [ "$DRY" -eq 1 ]; then
  echo "Simulación: instalar Launch Control MCP; no se ejecuta ningún cambio."
  run install -d -o root -g root -m 0755 /opt/launch-control
  run install -d -o lc-mcp -g lc-mcp -m 0750 /var/lib/lc-mcp
  run install -m 0644 "$ROOT/systemd/lc-mcp.service" /etc/systemd/system/lc-mcp.service
  exit 0
fi

if [ "$(id -u)" -ne 0 ]; then echo "ejecute con privilegios de instalación" >&2; exit 1; fi
if ! id lc-mcp >/dev/null 2>&1; then useradd --system --home-dir /var/lib/lc-mcp --shell /usr/sbin/nologin lc-mcp; fi
install -d -o root -g root -m 0755 /opt/launch-control
install -d -o lc-mcp -g lc-mcp -m 0750 /var/lib/lc-mcp
install -d -o root -g root -m 0755 /etc/launch-control
if [ -f /etc/caddy/Caddyfile ]; then cp -a /etc/caddy/Caddyfile "/etc/caddy/Caddyfile.backup.$(date -u +%Y%m%dT%H%M%SZ)"; fi
for unit in lc-mcp.service lc-ops-broker.socket lc-ops-broker@.service; do
  [ ! -e "/etc/systemd/system/$unit" ] || cp -a "/etc/systemd/system/$unit" "/etc/systemd/system/$unit.backup.$(date -u +%Y%m%dT%H%M%SZ)"
  install -m 0644 "$ROOT/systemd/$unit" "/etc/systemd/system/$unit"
done
cp -a "$ROOT"/. /opt/launch-control/
if [ -n "${STORE_URL:-}" ]; then
  for sql in db/mcp_auth.sql db/mcp_oauth.sql; do /usr/bin/psql "$STORE_URL" -X -v ON_ERROR_STOP=1 -f "/opt/launch-control/$sql"; done
fi
systemctl daemon-reload
if command -v caddy >/dev/null 2>&1 && [ -f /etc/caddy/Caddyfile ]; then caddy validate --config /etc/caddy/Caddyfile; fi
if [ "$START" -eq 1 ]; then systemctl reload caddy; systemctl enable --now lc-mcp.service; fi
