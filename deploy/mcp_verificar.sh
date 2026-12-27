#!/bin/sh
# Read-only post-install checks. Never reads or prints lc-mcp.env contents.
set -u
FAIL=0
ok() { printf 'OK  %s\n' "$*"; }
bad() { printf 'FAIL %s\n' "$*"; FAIL=1; }
# Desde otra máquina: sh deploy/mcp_verificar.sh --public HOST
PUBLIC_ONLY=0
if [ "$#" -eq 2 ] && [ "$1" = --public ]; then
  PUBLIC_ONLY=1
  IP=$2
elif [ "$#" -ne 0 ]; then
  echo 'uso: mcp_verificar.sh [--public HOST]' >&2
  exit 2
else
IP=$(/usr/bin/python3 - /etc/caddy/Caddyfile <<'PY'
import re,sys
try: s=open(sys.argv[1]).read()
except OSError: raise SystemExit(1)
m=re.search(r'(?m)^\s*default_sni\s+([^\s#{}]+)',s)
if not m: raise SystemExit(1)
print(m.group(1))
PY
) || { echo 'FAIL no se detectó default_sni'; exit 1; }
fi
case "$IP" in ''|-*|*[!a-zA-Z0-9.:-]*) bad 'host inválido'; exit 2 ;; esac
if [ "$PUBLIC_ONLY" = 0 ]; then
  for svc in lc-mcp.service lc-ops-broker.socket; do
    if systemctl is-active --quiet "$svc"; then ok "$svc activo"; else bad "$svc inactivo"; fi
  done
  if curl -q --silent --show-error --fail --max-time 5 http://127.0.0.1:8765/healthz >/dev/null 2>&1; then ok 'healthz local'; else bad 'healthz local'; fi
fi
# Sólo HTTPS con verificación de cadena y nombre. -q ignora ~/.curlrc.
# No imprimir cuerpos, cabeceras, datos de autorización ni cookies.
work=$(mktemp -d) || exit 1
trap 'rm -rf "$work"' EXIT
trap 'exit 1' HUP INT TERM
origin="https://$IP"
fetch_public() {
  route=$1
  shift
  code=$(curl -q -sS --proto '=https' --max-time 8 --max-filesize 65536 \
    -D "$work/headers" -o "$work/body" -w '%{http_code}' "$@" "$origin$route")
  rc=$?
  case "$rc" in
    0) return 0 ;;
    60) bad "TLS $route (curl 60): comprobar cadena, vigencia y SAN del certificado" ;;
    *) bad "$route: curl $rc" ;;
  esac
  return 1
}
for path in /.well-known/oauth-protected-resource/lc-mcp/mcp \
            /.well-known/oauth-protected-resource/lc-mcp \
            /.well-known/oauth-authorization-server/lc-mcp; do
  fetch_public "$path" || continue
  if [ "$code" != 200 ]; then bad "$path HTTP $code"; continue; fi
  if /usr/bin/python3 - "$work/body" "$origin" "$path" <<'PY'
import json, sys
file, origin, path = sys.argv[1:]
base = origin + '/lc-mcp'
try:
    with open(file, encoding='utf-8') as f:
        doc = json.load(f)
    if 'protected-resource' in path:
        valid = (doc.get('resource') == base + '/mcp'
                 and doc.get('authorization_servers') == [base])
    else:
        valid = (doc.get('issuer') == base
                 and doc.get('authorization_endpoint') == base + '/authorize'
                 and doc.get('token_endpoint') == base + '/token'
                 and doc.get('registration_endpoint') == base + '/register'
                 and isinstance(doc.get('code_challenge_methods_supported'), list)
                 and 'S256' in doc.get('code_challenge_methods_supported', []))
except (OSError, ValueError, TypeError, AttributeError):
    valid = False
sys.exit(0 if valid else 1)
PY
  then ok "TLS y metadatos $path"; else bad "metadatos inesperados $path"; fi
done
if fetch_public /lc-mcp/mcp -X POST -H 'Content-Type: application/json' --data '{}'; then
  if [ "$code" = 401 ] && grep -Eqi '^WWW-Authenticate:[[:space:]]*Bearer([[:space:]]|$)' "$work/headers"; then
    ok 'MCP sin token devuelve 401 y WWW-Authenticate Bearer'
  else bad "MCP sin token esperaba 401 y WWW-Authenticate Bearer (HTTP $code)"; fi
fi
if fetch_public / --head; then
  case "$code" in 2*|3*) ok "raíz HTTPS ($code)" ;; *) bad "raíz HTTPS HTTP $code" ;; esac
fi
if [ "$PUBLIC_ONLY" = 1 ]; then exit "$FAIL"; fi
for spec in '/etc/launch-control/lc-mcp.env:600:lc-mcp' '/etc/launch-control/lc-ops.json:600:root' '/etc/systemd/system/lc-mcp.service:644:root'; do
  path=${spec%%:*}; rest=${spec#*:}; mode=${rest%%:*}; owner=${rest#*:}
  if [ -f "$path" ] && [ "$(stat -c %a "$path")" = "$mode" ] && [ "$(stat -c %U "$path")" = "$owner" ]; then ok "permisos $path"; else bad "permisos/propietario $path"; fi
done
security=$(systemd-analyze security lc-mcp.service 2>&1 || true)
score=$(printf '%s\n' "$security" | sed -n 's/.*Overall exposure level: *//p' | head -n 1)
if [ -n "$score" ]; then ok "systemd-analyze security lc-mcp.service: $score"; else bad 'systemd-analyze security no produjo puntaje'; fi
groups=$(id -nG lc-mcp 2>/dev/null || true)
case " $groups " in *' docker '*|*' sudo '*) bad 'lc-mcp pertenece a docker o sudo' ;; *) [ -n "$groups" ] && ok 'lc-mcp no pertenece a docker ni sudo' || bad 'usuario lc-mcp ausente' ;; esac
exit "$FAIL"
