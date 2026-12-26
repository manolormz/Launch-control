#!/usr/bin/env bash
# lanza la SIGUIENTE mision poly pendiente (cola con claim). exit 0 si lanzo, 1 si no hay.
export HOME=/home/atalaya
AG=$HOME/poly-agentes; CODEX=$HOME/.local/bin/codex; LCDIR=/etc/launch-control
PX="$(grep -E '^PROXY_URL=' /home/atalaya/atalaya/.env | head -1 | cut -d= -f2- | tr -d '"')"
STORE="$(grep -E '^STORE_URL=' "$LCDIR/store.env" | head -1 | cut -d= -f2- | tr -d '"')"
PSQL="$(command -v psql || echo /usr/bin/psql)"
sq(){ timeout 10 "$PSQL" "$STORE" -tAc "$1" 2>/dev/null; }
for pf in $(ls "$AG/prompts"/full-*.md 2>/dev/null | sort -t- -k2 -n); do
  name="$(basename "$pf" .md)"; name="${name#full-}"; repo="repo-$name"; final="$(readlink -f "$AG/logs")/$name.final.md"
  [ -d "$AG/$repo" ] || continue
  [ -s "$final" ] && continue
  running=0
  for p in $(pgrep -x codex 2>/dev/null); do
    tr '\0' ' ' </proc/$p/cmdline 2>/dev/null | grep -qF "/$repo " && { running=1; break; }
  done
  [ "$running" = 1 ] && continue
  cl="$(sq "insert into launch_control.claims(fleet_id,mission,claimed_by,status) values('polymarket-main','$name','supervisor','active') on conflict (fleet_id,mission) where status='active' do nothing returning claim_id")"
  [ -z "$cl" ] && continue
  sq "insert into launch_control.runs(fleet_id,started_at,note) values('polymarket-main',now(),'$name')" >/dev/null
  setsid env PROXY_URL="$PX" "$CODEX" exec --ignore-user-config -s workspace-write -c sandbox_workspace_write.network_access=false --skip-git-repo-check -C "$AG/$repo" -o "$final" - <"$pf" >"$AG/logs/$name.log" 2>&1 &
  exit 0
done
exit 1
