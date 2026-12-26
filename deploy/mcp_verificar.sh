#!/bin/sh
# Read-only post-install checks. Never reads or prints lc-mcp.env contents.
set -u
FAIL=0
ok() { printf 'OK  %s\n' "$*"; }
bad() { printf 'FAIL %s\n' "$*"; FAIL=1; }
IP=$(/usr/bin/python3 - /etc/caddy/Caddyfile <<'PY'
import re,sys
try: s=open(sys.argv[1]).read()
except OSError: raise SystemExit(1)
m=re.search(r'(?m)^\s*default_sni\s+([^\s#{}]+)',s)
if not m: raise SystemExit(1)
print(m.group(1))
PY
) || { echo 'FAIL no se detectó default_sni'; exit 1; }
for svc in lc-mcp.service lc-ops-broker.socket; do
  if systemctl is-active --quiet "$svc"; then ok "$svc activo"; else bad "$svc inactivo"; fi
done
if curl --silent --show-error --fail --max-time 5 http://127.0.0.1:8765/healthz >/dev/null 2>&1; then ok 'healthz local'; else bad 'healthz local'; fi
for path in /.well-known/oauth-protected-resource/lc-mcp /.well-known/oauth-authorization-server/lc-mcp; do
  code=$(curl -k -sS -o /dev/null -w '%{http_code}' --max-time 8 "https://$IP$path" 2>/dev/null || true)
  case "$code" in 200) ok "well-known $path" ;; *) bad "well-known $path respondió ${code:-sin respuesta}" ;; esac
done
headers=$(mktemp)
code=$(curl -k -sS -D "$headers" -o /dev/null -w '%{http_code}' --max-time 8 -X POST -H 'Content-Type: application/json' --data '{}' "https://$IP/lc-mcp/mcp" 2>/dev/null || true)
if [ "$code" = 401 ] && grep -qi '^WWW-Authenticate:' "$headers"; then ok 'MCP sin token devuelve 401 y WWW-Authenticate'; else bad 'MCP sin token no devuelve 401 con WWW-Authenticate'; fi
rm -f "$headers"
code=$(curl -k -sS -o /dev/null -w '%{http_code}' --max-time 8 "https://$IP/" 2>/dev/null || true)
case "$code" in 2*|3*) ok "code-server en raíz ($code)" ;; *) bad "code-server en raíz respondió ${code:-sin respuesta}" ;; esac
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
