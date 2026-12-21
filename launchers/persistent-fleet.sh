#!/usr/bin/env bash
# Launcher genérico de flota persistente (soporta codex y gemini, y misión parametrizable).
# Cada corrida: clon base + git WORKTREE aislado por agente, lanza UN agente con la misión,
# y al terminar BORRA su worktree -> el disco se autolimita a los agentes vivos.
#
# Conf del fleet (/etc/launch-control/fleets/<fleet>.conf):
#   PROJECT, REPO (owner/repo), BRANCH (default main), MATCH (= $HOME/fleets/<PROJECT>),
#   MISSION_FILE (default persistent-fix.md), RUNNER (codex | gemini, default codex).
set -uo pipefail
export HOME=/home/atalaya
FLEET="${1:?uso: persistent-fleet.sh <fleet>}"
LCDIR=/etc/launch-control
CONF="$LCDIR/fleets/$FLEET.conf"; [ -f "$CONF" ] || exit 1
PROJECT="$FLEET"; REPO=""; BRANCH="main"; MISSION_FILE="persistent-fix.md"; RUNNER="codex"
# shellcheck disable=SC1090
. "$CONF"
[ -n "$REPO" ] || { echo "falta REPO en $CONF" >&2; exit 1; }
CODEX="$HOME/.local/bin/codex"
MISSION="/opt/launch-control/missions/$MISSION_FILE"
BASE="$HOME/fleets/$PROJECT"; REPOD="$BASE/repo"
PX="$(grep -E '^PROXY_URL=' "$HOME/atalaya/.env" 2>/dev/null | head -1 | cut -d= -f2- | tr -d '"')"
GHT="$(grep -oP 'manolormz:\K[^@]+' "$HOME/.git-credentials" 2>/dev/null)"
GEMINI_API_KEY=""; [ -f "$LCDIR/gemini.env" ] && . "$LCDIR/gemini.env"
mkdir -p "$BASE/logs"

# clon base (shallow) si falta; si no, actualizar
if [ ! -d "$REPOD/.git" ]; then
  git clone --depth 50 "https://github.com/$REPO" "$REPOD" >/dev/null 2>&1 || exit 1
fi
git -C "$REPOD" fetch -q --depth 50 origin "$BRANCH" 2>/dev/null

# higiene de worktrees
git -C "$REPOD" worktree prune 2>/dev/null
find "$BASE" -maxdepth 1 -name 'wt-*' -type d -mmin +360 -exec rm -rf {} + 2>/dev/null

# worktree aislado para este agente
id="a$(date +%s%N)"; wt="$BASE/wt-$id"
git -C "$REPOD" worktree add -q --detach "$wt" "origin/$BRANCH" 2>/dev/null || { git -C "$REPOD" worktree prune 2>/dev/null; exit 1; }

# lanzar UN agente (codex o gemini) con la misión; al terminar, auto-borra su worktree.
export PX GHT CODEX wt MISSION REPOD BASE id RUNNER GEMINI_API_KEY
setsid bash -c '
  if [ "$RUNNER" = "gemini" ]; then
    cd "$wt" && env PROXY_URL="$PX" HTTPS_PROXY="$PX" GH_TOKEN="$GHT" GITHUB_TOKEN="$GHT" GEMINI_API_KEY="$GEMINI_API_KEY" \
      gemini --yolo -p "$(cat "$MISSION")" >"$BASE/logs/$id.log" 2>&1
  else
    env PROXY_URL="$PX" GH_TOKEN="$GHT" GITHUB_TOKEN="$GHT" \
      "$CODEX" exec --dangerously-bypass-approvals-and-sandbox --skip-git-repo-check \
      -c tools.web_search=true -C "$wt" "$(cat "$MISSION")" >"$BASE/logs/$id.log" 2>&1
  fi
  git -C "$REPOD" worktree remove --force "$wt" 2>/dev/null || rm -rf "$wt"
  git -C "$REPOD" worktree prune 2>/dev/null
' </dev/null >/dev/null 2>&1 &
exit 0
