#!/usr/bin/env bash
# Launcher genérico de flota persistente.
# Cada corrida: asegura un clon base del repo, crea un git WORKTREE aislado para este agente
# (así N agentes trabajan el mismo repo sin pisarse y sin N clones completos), y lanza UN
# codex con la misión persistente. El supervisor respawnea para mantener el nivel efectivo.
#
# Lee del conf del fleet (/etc/launch-control/fleets/<fleet>.conf): PROJECT, REPO (owner/repo),
# BRANCH (default main), MATCH (= $HOME/fleets/<PROJECT>, para el bulkhead del supervisor).
set -uo pipefail
export HOME=/home/atalaya
FLEET="${1:?uso: persistent-fleet.sh <fleet>}"
LCDIR=/etc/launch-control
CONF="$LCDIR/fleets/$FLEET.conf"; [ -f "$CONF" ] || exit 1
PROJECT="$FLEET"; REPO=""; BRANCH="main"
# shellcheck disable=SC1090
. "$CONF"
[ -n "$REPO" ] || { echo "falta REPO en $CONF" >&2; exit 1; }
CODEX="$HOME/.local/bin/codex"
MISSION="/opt/launch-control/missions/persistent-fix.md"
BASE="$HOME/fleets/$PROJECT"; REPOD="$BASE/repo"
PX="$(grep -E '^PROXY_URL=' "$HOME/atalaya/.env" 2>/dev/null | head -1 | cut -d= -f2- | tr -d '"')"
GHT="$(grep -oP 'manolormz:\K[^@]+' "$HOME/.git-credentials" 2>/dev/null)"
mkdir -p "$BASE/logs"

# clon base (shallow) si falta; si no, actualizar
if [ ! -d "$REPOD/.git" ]; then
  git clone --depth 50 "https://github.com/$REPO" "$REPOD" >/dev/null 2>&1 || exit 1
fi
git -C "$REPOD" fetch -q --depth 50 origin "$BRANCH" 2>/dev/null

# higiene de worktrees: podar los registrados y borrar los de más de 6 h
git -C "$REPOD" worktree prune 2>/dev/null
find "$BASE" -maxdepth 1 -name 'wt-*' -type d -mmin +360 -exec rm -rf {} + 2>/dev/null

# worktree aislado para este agente (detached en origin/BRANCH; el agente crea su propia rama al corregir)
id="a$(date +%s%N)"; wt="$BASE/wt-$id"
git -C "$REPOD" worktree add -q --detach "$wt" "origin/$BRANCH" 2>/dev/null || { git -C "$REPOD" worktree prune 2>/dev/null; exit 1; }

# lanzar UN codex con la misión persistente, en el worktree, a través del proxy MX.
# GH_TOKEN/GITHUB_TOKEN para que el agente pueda abrir PRs con gh/API.
# Al TERMINAR el agente, su worktree (con node_modules) se borra solo -> el disco
# se autolimita a los agentes VIVOS, sin acumulación entre ciclos.
export PX GHT CODEX wt MISSION REPOD BASE id
setsid bash -c '
  env PROXY_URL="$PX" GH_TOKEN="$GHT" GITHUB_TOKEN="$GHT" \
    "$CODEX" exec --dangerously-bypass-approvals-and-sandbox --skip-git-repo-check \
    -c tools.web_search=true -C "$wt" "$(cat "$MISSION")" \
    >"$BASE/logs/$id.log" 2>&1
  git -C "$REPOD" worktree remove --force "$wt" 2>/dev/null || rm -rf "$wt"
  git -C "$REPOD" worktree prune 2>/dev/null
' </dev/null >/dev/null 2>&1 &
exit 0
