#!/bin/sh
set -eu
ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT HUP INT TERM
bash -n "$ROOT/deploy/mcp_instalar.sh"
bash -n "$ROOT/deploy/mcp_reversa.sh"
bash -n "$ROOT/deploy/mcp_verificar.sh"
sh "$ROOT/deploy/mcp_instalar.sh" --dry-run >"$TMP/dry"
grep -q 'Dry run exacto' "$TMP/dry"
mkdir -p "$TMP/prefix/bin" "$TMP/prefix/mcp"
printf 'sentinel\n' >"$TMP/prefix/bin/lc-missions"
printf 'old module\n' >"$TMP/prefix/mcp/stale.py"
LC_MCP_PACKAGE_TEST=1 LC_MCP_PREFIX="$TMP/prefix" sh "$ROOT/deploy/mcp_instalar.sh" --dry-run
test ! -e "$TMP/prefix/.git"
test ! -e "$TMP/prefix/mcp/stale.py"
test -f "$TMP/prefix/mcp/main.py"
test ! -e "$TMP/prefix/mcp/test_server.py"
test "$(cat "$TMP/prefix/bin/lc-missions")" = sentinel
test -x "$TMP/prefix/bin/lc-ops-broker"
cat >"$TMP/Caddyfile" <<'CADDY'
{
    default_sni 203.0.113.10
}
https://203.0.113.10 {
    tls {
        issuer acme {
            profile shortlived
        }
    }
    reverse_proxy 127.0.0.1:8080
}
CADDY
cp "$TMP/Caddyfile" "$TMP/original"
sh "$ROOT/deploy/mcp_instalar.sh" --render-caddy "$TMP/Caddyfile" "$TMP/one"
sh "$ROOT/deploy/mcp_instalar.sh" --render-caddy "$TMP/one" "$TMP/two"
cmp "$TMP/one" "$TMP/two"
python3 - "$TMP/one" <<'PY'
import sys
s=open(sys.argv[1]).read()
site=s.index('https://203.0.113.10 {'); end=s.index('\n}',site)
body=s[site:end]
assert body.count('# lc-mcp inicio') == 1 and body.count('# lc-mcp fin') == 1
assert body.index('# lc-mcp inicio') < body.index('# lc-mcp fin')
assert body.index('handle /.well-known/oauth-protected-resource/lc-mcp*') > 0
assert body.index('handle /.well-known/oauth-authorization-server/lc-mcp*') > 0
assert body.index('handle_path /lc-mcp/*') > 0
assert 'reverse_proxy 127.0.0.1:8080' in body
assert body.index('handle_path /lc-mcp/*') < body.index('handle {')
assert 'reverse_proxy 127.0.0.1:8765' in body
PY
sh "$ROOT/deploy/mcp_reversa.sh" --strip-caddy "$TMP/one" "$TMP/restored"
cmp "$TMP/original" "$TMP/restored"
# Exercise operator SQL/argv with an injected runner: no database is contacted.
STORE_URL='postgresql://example.invalid/db' python3 - "$ROOT/scripts/lc-mcp-operador" <<'PY'
import contextlib, importlib.machinery, importlib.util, io, os, sys
loader=importlib.machinery.SourceFileLoader('operator_cli',sys.argv[1]); spec=importlib.util.spec_from_loader('operator_cli',loader); m=importlib.util.module_from_spec(spec); loader.exec_module(m)
calls=[]
def run(argv,**kw): calls.append((argv,kw)); return type('R',(),{'stdout':'ana\tactivo\n'})()
out=io.StringIO()
with contextlib.redirect_stdout(out): m.main(['alta','ana','operador'],runner=run)
a,k=calls[-1]
assert k['shell'] is False and k['check'] is True and a[:5]==['/usr/bin/psql',os.environ['STORE_URL'],'-X','-qAt','-v']
assert a[-1].startswith('-c') is False
sql=a[a.index('-c')+1]
assert "INSERT INTO launch_control.mcp_operators" in sql and "token_hash" in sql
assert "UPDATE launch_control.mcp_oauth_tokens SET revoked_at=now()" in sql
assert "DELETE FROM launch_control.mcp_oauth_codes" in sql
assert ":'digest'" in sql and 'ana' not in sql
assert len(out.getvalue().strip())==64 and all(c in '0123456789abcdef' for c in out.getvalue().strip())
calls.clear(); m.main(['permiso','ana','postulador-mx','deploy.read','quitar'],runner=run)
a,k=calls[-1]; sql=a[-1]
assert 'UPDATE launch_control.mcp_grants SET active=false' in sql
assert ":'op'" in sql and ":'project'" in sql and ":'operation'" in sql
assert k['shell'] is False
PY
if command -v caddy >/dev/null 2>&1; then
  caddy validate --adapter caddyfile --config "$TMP/one"
  caddy adapt --config "$TMP/one" --adapter caddyfile >/dev/null
fi
printf 'mcp_paquete: OK\n'
