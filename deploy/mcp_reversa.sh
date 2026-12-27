#!/bin/sh
set -eu
BACKUP= BORRAR=0
if [ "${1:-}" = --strip-caddy ]; then
  [ "$#" -eq 3 ] || { echo 'uso de test: --strip-caddy entrada salida' >&2; exit 2; }
  /usr/bin/python3 - "$2" "$3" <<'PY'
import re,sys
s=open(sys.argv[1],encoding='utf8').read(); a='# lc-mcp inicio'; b='# lc-mcp fin'
if a in s:
 i=s.rfind('\n',0,s.index(a))+1; j=s.find(b,i)
 if j<0: raise SystemExit('bloque lc-mcp incompleto')
 j=s.index('\n',j)+1 if '\n' in s[j:] else len(s)
 s=s[:i]+s[j:]
s=re.sub(r'(?m)^[ \t]*handle\s*\{\n[ \t]*reverse_proxy 127\.0\.0\.1:8080\n([ \t]*)\}',r'\1reverse_proxy 127.0.0.1:8080',s,count=1)
open(sys.argv[2],'w',encoding='utf8').write(s)
PY
  exit $?
fi
while [ "$#" -gt 0 ]; do case "$1" in
  --respaldo) [ "$#" -ge 2 ] || { echo '--respaldo requiere directorio' >&2; exit 2; }; BACKUP=$2; shift 2 ;;
  --borrar-datos) BORRAR=1; shift ;;
  *) echo "uso: $0 [--respaldo /var/backups/launch-control/<fecha>-mcp] [--borrar-datos]" >&2; exit 2 ;;
esac; done
[ "$(id -u)" -eq 0 ] || { echo 'ejecute con sudo' >&2; exit 1; }
systemctl disable --now lc-mcp.service lc-ops-broker.socket 2>/dev/null || true
CF=/etc/caddy/Caddyfile
if [ -n "$BACKUP" ] && [ ! -f "$BACKUP/Caddyfile" ]; then echo "no existe $BACKUP/Caddyfile" >&2; exit 1; fi
if [ -f "$CF" ]; then
  TMP=$(mktemp); OLD=$(mktemp)
  cp -a "$CF" "$OLD"
  trap 'rm -f "$TMP" "$OLD"' EXIT HUP INT TERM
  if [ -n "$BACKUP" ]; then cp -a "$BACKUP/Caddyfile" "$TMP"; else
  /usr/bin/python3 - "$CF" "$TMP" <<'PY'
import re,sys
s=open(sys.argv[1],encoding='utf8').read(); a='# lc-mcp inicio'; b='# lc-mcp fin'
if a in s:
 i=s.rfind('\n',0,s.index(a))+1; j=s.find(b,i)
 if j<0: raise SystemExit('bloque lc-mcp incompleto')
 j=s.index('\n',j)+1 if '\n' in s[j:] else len(s)
 s=s[:i]+s[j:]
s=re.sub(r'(?m)^[ \t]*handle\s*\{\n[ \t]*reverse_proxy 127\.0\.0\.1:8080\n([ \t]*)\}',r'\1reverse_proxy 127.0.0.1:8080',s,count=1)
open(sys.argv[2],'w',encoding='utf8').write(s)
PY
  fi
  caddy validate --adapter caddyfile --config "$TMP"
  install -o root -g root -m 0644 "$TMP" "$CF"
  if ! systemctl reload caddy; then install -o root -g root -m 0644 "$OLD" "$CF"; systemctl reload caddy || true; echo 'recarga de Caddy falló; se restauró la configuración anterior' >&2; exit 1; fi
fi
if [ "$BORRAR" -eq 1 ]; then
  [ -r /etc/launch-control/store.env ] || { echo 'falta store.env' >&2; exit 1; }
  set -a; . /etc/launch-control/store.env; set +a
  [ -n "${LC_ADMIN_DB_URL:-${STORE_URL:-}}" ] || { echo 'LC_ADMIN_DB_URL o STORE_URL requerido' >&2; exit 1; }
  /usr/bin/psql "${LC_ADMIN_DB_URL:-$STORE_URL}" -X -v ON_ERROR_STOP=1 -1 -c 'DROP TABLE IF EXISTS launch_control.mcp_oauth_tokens, launch_control.mcp_oauth_codes, launch_control.mcp_oauth_clients, launch_control.mcp_grants, launch_control.mcp_operators CASCADE;'
  unset STORE_URL LC_ADMIN_DB_URL
fi
echo 'Reversa completada; datos y usuario lc-mcp conservados salvo --borrar-datos.'
