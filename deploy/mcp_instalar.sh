#!/bin/sh
set -eu

DRY=1 START=0 NO_SQL=0 RENDER_IN= RENDER_OUT=
if [ "${1:-}" = --render-caddy ]; then
  [ "$#" -eq 3 ] || { echo 'uso de test: --render-caddy entrada salida' >&2; exit 2; }
  RENDER_IN=$2 RENDER_OUT=$3; shift 3
fi
for arg in "$@"; do case "$arg" in
  --dry-run) DRY=1 ;; --aplicar) DRY=0 ;; --arrancar) START=1 ;; --sin-sql) NO_SQL=1 ;;
  *) echo "uso: $0 [--dry-run|--aplicar] [--arrancar] [--sin-sql]" >&2; exit 2 ;;
esac; done
# Private deterministic fixture interface used by tests/mcp_paquete.sh.
ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
ACTION() { if [ "$DRY" -eq 1 ]; then printf '+ '; printf '%s ' "$@"; printf '\n'; else "$@"; fi; }
err() { echo "mcp_instalar: $*" >&2; exit 1; }
install_package() {
  prefix=$1
  rm -rf "$prefix/mcp"
  if [ "${LC_MCP_PACKAGE_TEST:-0}" = 1 ]; then install -d -m 0755 "$prefix/mcp" "$prefix/bin"
  else install -d -o root -g root -m 0755 "$prefix/mcp" "$prefix/bin"; fi
  cp -a "$ROOT/mcp/." "$prefix/mcp/"
  find "$prefix/mcp" -type d -name __pycache__ -prune -exec rm -rf {} +
  find "$prefix/mcp" -type f -name 'test_*.py' -delete
  if [ "${LC_MCP_PACKAGE_TEST:-0}" = 1 ]; then install -m 0755 "$ROOT/bin/lc-ops-broker" "$prefix/bin/lc-ops-broker"
  else install -o root -g root -m 0755 "$ROOT/bin/lc-ops-broker" "$prefix/bin/lc-ops-broker"; fi
}

# Package-only fixture mode; used solely by tests with an isolated fake prefix.
if [ "${LC_MCP_PACKAGE_TEST:-0}" = 1 ]; then
  [ -n "${LC_MCP_PREFIX:-}" ] || err 'LC_MCP_PREFIX requerido para fixture'
  install_package "$LC_MCP_PREFIX"
  exit 0
fi

# Resolve and render Caddy config using only Python's standard library. The helper
# is also exercised by tests with a fixture and never accepts arbitrary directives.
render_caddy() {
  /usr/bin/python3 - "$1" "$2" <<'PY'
import re,sys
src,dst=sys.argv[1:]
s=open(src,encoding='utf-8').read()
begin='# lc-mcp inicio'; end='# lc-mcp fin'
if begin in s:
    a=s.index(begin); b=s.find(end,a)
    if b<0: raise SystemExit('bloque lc-mcp incompleto')
    line_start=s.rfind('\n',0,a)+1
    b=s.index('\n',b)+1 if '\n' in s[b:] else len(s)
    s=s[:line_start]+s[b:]
site=re.search(r'(?m)^https://[^\s{]+\s*\{',s)
if not site: raise SystemExit('no se encontró el sitio https existente')
start=s.index('{',site.start()); depth=0; finish=None; quote=False; esc=False
for i in range(start,len(s)):
 c=s[i]
 if quote:
  if esc: esc=False
  elif c=='\\': esc=True
  elif c=='"': quote=False
 elif c=='"': quote=True
 elif c=='{': depth+=1
 elif c=='}':
  depth-=1
  if depth==0: finish=i; break
if finish is None: raise SystemExit('sitio https sin cerrar')
body=s[start+1:finish]
if 'reverse_proxy 127.0.0.1:8080' not in body: raise SystemExit('reverse_proxy code-server esperado no encontrado')
# Undo the fallback wrapper from an earlier package render before rebuilding it.
body=re.sub(r'(?m)^[ \t]*handle\s*\{\n[ \t]*reverse_proxy 127\.0\.0\.1:8080\n([ \t]*)\}',r'\1reverse_proxy 127.0.0.1:8080',body,count=1)
block='''\n\t# lc-mcp inicio
\thandle /.well-known/oauth-protected-resource/lc-mcp* {
\t\treverse_proxy 127.0.0.1:8765
\t}
\thandle /.well-known/oauth-authorization-server/lc-mcp* {
\t\treverse_proxy 127.0.0.1:8765
\t}
\thandle_path /lc-mcp/* {
\t\treverse_proxy 127.0.0.1:8765
\t}
'''
# Existing proxy becomes fallback handle, preserving every other site directive.
if not re.search(r'(?m)^\s*handle\s*\{[^}]*reverse_proxy 127\.0\.0\.1:8080',body):
 body=re.sub(r'(?m)^([ \t]*)reverse_proxy 127\.0\.0\.1:8080\s*$',r'\1handle {\n\1\treverse_proxy 127.0.0.1:8080\n\1}',body,count=1)
fallback=re.search(r'(?m)^[ \t]*handle\s*\{\n[ \t]*reverse_proxy 127\.0\.0\.1:8080\n[ \t]*\}',body)
if not fallback: raise SystemExit('no se pudo envolver code-server')
fallback_text=fallback.group(0)
body=body[:fallback.start()]+body[fallback.end():]
body=body.rstrip()
block += '\t# lc-mcp fin\n'
s=s[:start+1]+body+block+fallback_text+'\n'+s[finish:]
open(dst,'w',encoding='utf-8').write(s)
PY
}

if [ -n "$RENDER_IN" ]; then render_caddy "$RENDER_IN" "$RENDER_OUT"; exit 0; fi

if [ "$DRY" -eq 1 ]; then
  echo "Dry run exacto (sin cambios):"
  echo "1. prerequisitos: id -u=0, /usr/bin/python3, /usr/bin/psql, /usr/bin/systemctl, /usr/bin/caddy, /etc/launch-control/store.env, /etc/caddy/Caddyfile"
  if [ "$NO_SQL" -eq 0 ]; then echo "2. SQL atómico: psql <LC_ADMIN_DB_URL|STORE_URL> -X -q -v ON_ERROR_STOP=1 -1 -f db/mcp_auth.sql -f db/mcp_oauth.sql"; else echo "2. SQL omitido por --sin-sql"; fi
  echo "3. respaldo: /var/backups/launch-control/<UTC>-mcp/{Caddyfile,mcp,bin-lc-ops-broker,lc-mcp.env,lc-ops.json,unidades existentes}"
  echo "4. groupadd --system lc-ops; useradd --system --shell /usr/sbin/nologin --user-group lc-mcp; usermod -g lc-mcp -G lc-ops lc-mcp"
  echo "5. crear lc-mcp.env modo 0600, dueño lc-mcp (STORE_URL, LC_MCP_PUBLIC_URL, LC_MCP_LISTEN, LC_MCP_PORT, LC_OPS_SOCKET, clave aleatoria; valores secretos ocultos)"
  echo "6. instalar código en /opt/launch-control, ejemplo etc/lc-ops.json.example si falta, tres unidades en /etc/systemd/system"
  echo "7. renderizar Caddyfile a temporal; caddy validate --adapter caddyfile; instalar; systemctl reload caddy; ante fallo restaurar respaldo y recargar"
  [ "$START" -eq 0 ] || echo "8. systemctl enable --now lc-ops-broker.socket lc-mcp.service"
  exit 0
fi
[ "$(id -u)" -eq 0 ] || err 'ejecute con sudo'
for x in /usr/bin/python3 /usr/bin/psql /usr/bin/systemctl /usr/bin/caddy; do [ -x "$x" ] || err "falta prerequisito: $x"; done
[ -r /etc/os-release ] && grep -q '^ID=ubuntu$' /etc/os-release || err 'se requiere Ubuntu'
systemd_version=$(systemctl --version | awk 'NR==1 {print $2}')
[ "${systemd_version:-0}" -ge 255 ] 2>/dev/null || err 'se requiere systemd 255 o posterior'
caddy version 2>/dev/null | grep -q '^v2\.' || err 'se requiere Caddy 2'
[ -r /etc/launch-control/store.env ] || err 'falta /etc/launch-control/store.env'
[ "$(stat -c %a /etc/launch-control/store.env)" = 600 ] && [ "$(stat -c %U /etc/launch-control/store.env)" = atalaya ] || err 'store.env debe ser modo 0600 y pertenecer a atalaya'
[ -r /etc/caddy/Caddyfile ] || err 'falta /etc/caddy/Caddyfile'
grep -Eq '^\{[[:space:]]*$' /etc/caddy/Caddyfile || :
SNI=$(/usr/bin/python3 - /etc/caddy/Caddyfile <<'PY'
import re,sys
s=open(sys.argv[1]).read(); m=re.search(r'(?m)^\s*default_sni\s+([^\s#{}]+)',s)
if not m: raise SystemExit('default_sni no encontrado')
print(m.group(1))
PY
) || err 'no se pudo detectar default_sni'
case "$SNI" in *[!A-Za-z0-9.:-]*|'') err 'default_sni inválido' ;; esac
# Read environment without echoing any value. STORE_URL's shell assignment is required by store.env.
set -a
. /etc/launch-control/store.env
set +a
DB_URL=${LC_ADMIN_DB_URL:-${STORE_URL:-}}
[ "$NO_SQL" -eq 1 ] || [ -n "$DB_URL" ] || err 'STORE_URL/LC_ADMIN_DB_URL requerido; use --sin-sql después de aplicar SQL externamente'
if [ "$NO_SQL" -eq 0 ]; then
  if ! /usr/bin/psql "$DB_URL" -X -q -v ON_ERROR_STOP=1 -1 -f "$ROOT/db/mcp_auth.sql" -f "$ROOT/db/mcp_oauth.sql" >/dev/null 2>&1; then
    echo 'SQL MCP no aplicado: antes de reintentar, aplique db/mcp_auth.sql y db/mcp_oauth.sql con un rol que pueda crear tablas en launch_control; luego use --sin-sql.' >&2
    exit 1
  fi
fi
[ -n "${STORE_URL:-}" ] || err 'STORE_URL faltante en store.env'
STAMP=$(date -u +%Y%m%dT%H%M%SZ)
BACKUP=/var/backups/launch-control/${STAMP}-mcp
install -d -o root -g root -m 0700 "$BACKUP"
cp -a /etc/caddy/Caddyfile "$BACKUP/Caddyfile"
if [ -e /opt/launch-control/mcp ]; then cp -a /opt/launch-control/mcp "$BACKUP/mcp"; fi
if [ -e /opt/launch-control/bin/lc-ops-broker ]; then cp -a /opt/launch-control/bin/lc-ops-broker "$BACKUP/bin-lc-ops-broker"; fi
for f in /etc/launch-control/lc-mcp.env /etc/launch-control/lc-ops.json /etc/systemd/system/lc-mcp.service /etc/systemd/system/lc-ops-broker.socket /etc/systemd/system/lc-ops-broker@.service; do [ ! -e "$f" ] || cp -a "$f" "$BACKUP/$(basename "$f")"
done
[ "$(getent group lc-ops || true)" ] || groupadd --system lc-ops
if ! id lc-mcp >/dev/null 2>&1; then useradd --system --home-dir /var/lib/lc-mcp --shell /usr/sbin/nologin --user-group lc-mcp; fi
usermod -g lc-mcp -G lc-ops -s /usr/sbin/nologin lc-mcp
install -d -o root -g root -m 0755 /opt/launch-control /etc/launch-control
install -d -o lc-mcp -g lc-mcp -m 0750 /var/lib/lc-mcp
install -d -o root -g lc-ops -m 0750 /var/lib/lc-ops
install -d -o root -g root -m 0750 /var/lib/lc-ops-stage /var/lib/lc-ops-backups
install -d -o root -g root -m 0750 /var/backups/launch-control
if [ ! -e /etc/launch-control/lc-ops.json ]; then install -m 0600 "$ROOT/etc/lc-ops.json.example" /etc/launch-control/lc-ops.json; chown root:root /etc/launch-control/lc-ops.json; fi
STATE_KEY=$(/usr/bin/python3 -c 'import secrets; print(secrets.token_hex(32))')
TMPENV=$(mktemp)
umask 077
export STORE_URL SNI STATE_KEY
/usr/bin/python3 - "$TMPENV" <<'PY'
import os,sys
def q(value):
    if '\n' in value or '\r' in value: raise SystemExit('valor de entorno multilínea inválido')
    return '"'+value.replace('\\','\\\\').replace('"','\\"')+'"'
with open(sys.argv[1],'w',encoding='utf8') as f:
    for k,v in (('STORE_URL',os.environ['STORE_URL']),('LC_MCP_PUBLIC_URL','https://'+os.environ['SNI']+'/lc-mcp'),
                ('LC_MCP_LISTEN','127.0.0.1:8765'),('LC_MCP_PORT','8765'),('LC_OPS_SOCKET','/run/lc-ops-broker.sock'),
                ('LC_MCP_STATE_KEY',os.environ['STATE_KEY'])):
        f.write(k+'='+q(v)+'\n')
PY
install -o lc-mcp -g lc-mcp -m 0600 "$TMPENV" /etc/launch-control/lc-mcp.env
rm -f "$TMPENV"; unset STORE_URL LC_ADMIN_DB_URL STATE_KEY DB_URL SNI
install_package /opt/launch-control
for unit in lc-mcp.service lc-ops-broker.socket lc-ops-broker@.service; do install -o root -g root -m 0644 "$ROOT/systemd/$unit" "/etc/systemd/system/$unit"; done
TMP=$(mktemp); trap 'rm -f "$TMP"' EXIT HUP INT TERM
render_caddy /etc/caddy/Caddyfile "$TMP"
if ! caddy validate --adapter caddyfile --config "$TMP"; then cp -a "$BACKUP/Caddyfile" /etc/caddy/Caddyfile; systemctl reload caddy || true; err "Caddy inválido; Caddyfile restaurado desde $BACKUP"; fi
install -o root -g root -m 0644 "$TMP" /etc/caddy/Caddyfile
if ! systemctl reload caddy; then cp -a "$BACKUP/Caddyfile" /etc/caddy/Caddyfile; systemctl reload caddy || true; err "recarga falló; Caddy restaurado desde $BACKUP"; fi
systemctl daemon-reload
if [ "$START" -eq 1 ]; then systemctl enable --now lc-ops-broker.socket lc-mcp.service; fi
echo "Instalado. Respaldo: $BACKUP (URL pública https://$SNI/lc-mcp)."
