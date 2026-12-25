#!/usr/bin/env bash
export HOME=/home/atalaya
AG=$HOME/.atalaya-agente; MIS=$AG/mision_cdmx_batch.txt; CODEX=$HOME/.local/bin/codex; LOGDIR=$AG/exec_logs; LCDIR=/etc/launch-control
PX="$(grep -E '^PROXY_URL=' /home/atalaya/atalaya/.env | head -1 | cut -d= -f2- | tr -d '"')"
STORE="$(grep -E '^STORE_URL=' "$LCDIR/store.env" | head -1 | cut -d= -f2- | tr -d '"')"
PSQL="$(command -v psql || echo /usr/bin/psql)"
wt=$((2 + RANDOM % 29)); d="$HOME/atalaya-f$wt"; [ -d "$d" ] || d="$HOME/atalaya"
mkdir -p "$LOGDIR"
timeout 10 "$PSQL" "$STORE" -tAc "insert into launch_control.runs(fleet_id,started_at,note) values('atalaya-cdmx',now(),'cdmx-batch')" >/dev/null 2>&1
setsid env PROXY_URL="$PX" "$CODEX" exec --ignore-user-config -s workspace-write -c sandbox_workspace_write.network_access=false --skip-git-repo-check -C "$d" "$(cat "$MIS")" </dev/null >"$LOGDIR/w$(date +%s%N).log" 2>&1 &
exit 0
