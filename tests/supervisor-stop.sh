#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
mkdir -p "$TMP/lc/fleets" "$TMP/bin" "$TMP/proc/4242"
touch "$TMP/lc/STOP"
printf 'STORE_URL=fake://local\n' >"$TMP/lc/store.env"
printf 'PROJECT=demo\nNMAX=4\nMATCH=/demo\nLAUNCH=%s\n' "$TMP/launch" >"$TMP/lc/fleets/demo.conf"
printf 'codex /demo\0' >"$TMP/proc/4242/cmdline"
printf 'present\n' >"$TMP/process-state"

cat >"$TMP/bin/pgrep" <<'EOF'
#!/usr/bin/env bash
[ -f "$TEST_PROCESS_STATE" ] && cat "$TEST_PROCESS_STATE" >/dev/null
if [ -f "$TEST_PROCESS_STATE" ] && [ "$(cat "$TEST_PROCESS_STATE")" = present ]; then
  echo 4242
fi
EOF
cat >"$TMP/bin/kill" <<'EOF'
#!/usr/bin/env bash
printf '%s\n' "$*" >>"$TEST_KILL_LOG"
rm -f "$TEST_PROCESS_STATE"
EOF
cat >"$TMP/bin/psql" <<'EOF'
#!/usr/bin/env bash
printf '%s\n' "$*" >>"$TEST_PSQL_LOG"
EOF
cat >"$TMP/launch" <<'EOF'
#!/usr/bin/env bash
touch "$TEST_LAUNCH_CALLED"
EOF
chmod +x "$TMP/bin/pgrep" "$TMP/bin/kill" "$TMP/bin/psql" "$TMP/launch"

TEST_PROCESS_STATE="$TMP/process-state" \
TEST_KILL_LOG="$TMP/kills" \
TEST_PSQL_LOG="$TMP/psql-calls" \
TEST_LAUNCH_CALLED="$TMP/launched" \
LC_SUPERVISOR_LCDIR="$TMP/lc" \
LC_SUPERVISOR_LOG="$TMP/supervisor.log" \
LC_SUPERVISOR_ONCE=1 \
LC_PROC_ROOT="$TMP/proc" \
PATH="$TMP/bin:$PATH" \
  bash "$ROOT/bin/lc-supervisor" demo

grep -q '^4242$' "$TMP/kills"
[ ! -e "$TMP/process-state" ]
[ ! -e "$TMP/launched" ]
grep -q 'stopped_flag' "$TMP/psql-calls"
echo 'ok: STOP reaps the fleet to zero and never calls LAUNCH'
