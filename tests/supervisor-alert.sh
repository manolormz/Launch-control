#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
mkdir -p "$TMP/lc/fleets" "$TMP/bin"
printf 'STORE_URL=fake://local\n' >"$TMP/lc/store.env"
cat >"$TMP/lc/fleets/demo.conf" <<EOF_CONF
PROJECT=demo
NMAX=1
MATCH=
LAUNCH=$TMP/failing-launch
EOF_CONF
cat >"$TMP/failing-launch" <<'MOCK'
#!/usr/bin/env bash
printf 'LC_ALERT|crit|demo|unsafe_config|NETWORK ausente o inválido\n' >&2
exit 1
MOCK
cat >"$TMP/bin/psql" <<'MOCK'
#!/usr/bin/env bash
printf '%s\n' "$*" >>"$TEST_PSQL_LOG"
case "$*" in *'select coalesce(f.desired_n'*) echo '1|1|t|f';; esac
MOCK
cat >"$TMP/bin/sleep" <<'MOCK'
#!/usr/bin/env bash
exit 0
MOCK
chmod +x "$TMP/failing-launch" "$TMP/bin/psql" "$TMP/bin/sleep"
TEST_PSQL_LOG="$TMP/psql.log" LC_SUPERVISOR_LCDIR="$TMP/lc" LC_SUPERVISOR_LOG="$TMP/supervisor.log" \
LC_SUPERVISOR_ONCE=1 PATH="$TMP/bin:$PATH" bash "$ROOT/bin/lc-supervisor" demo

grep -q "insert into launch_control.alerts(severity,fleet_id,kind,message) values('crit','demo','unsafe_config','NETWORK ausente o inválido')" "$TMP/psql.log"
echo 'ok: supervisor stores LC_ALERT launcher failures'
