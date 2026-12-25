#!/usr/bin/env bash
# Launcher genérico de flota persistente (soporta codex y gemini, y misión parametrizable).
# Cada corrida: clon base + git WORKTREE aislado por agente, lanza UN agente con la misión,
# y al terminar BORRA su worktree -> el disco se autolimita a los agentes vivos.
#
# Conf del fleet (/etc/launch-control/fleets/<fleet>.conf):
#   PROJECT, REPO (owner/repo), BRANCH (default main), MATCH (= $HOME/fleets/<PROJECT>),
#   MISSION_FILE (default persistent-fix.md), RUNNER (codex | gemini, default codex).
#   SANDBOX=workspace-write habilita el sandbox de Codex; NETWORK=1 habilita red.
#   GH_TOKEN_FILE apunta a un archivo con un token GitHub dedicado a esta flota.
set -uo pipefail
export HOME=/home/atalaya
FLEET="${1:?uso: persistent-fleet.sh <fleet>}"
LCDIR=/etc/launch-control
CONF="$LCDIR/fleets/$FLEET.conf"; [ -f "$CONF" ] || exit 1
PROJECT="$FLEET"; REPO=""; BRANCH="main"; MISSION_FILE="persistent-fix.md"; RUNNER="codex"
SANDBOX=""; NETWORK="0"; GH_TOKEN_FILE=""
# shellcheck disable=SC1090
. "$CONF"
[ -n "$REPO" ] || { echo "falta REPO en $CONF" >&2; exit 1; }
CODEX="$HOME/.local/bin/codex"
MISSION="/opt/launch-control/missions/$MISSION_FILE"
BASE="$HOME/fleets/$PROJECT"; REPOD="$BASE/repo"
PX="$(grep -E '^PROXY_URL=' "$HOME/atalaya/.env" 2>/dev/null | head -1 | cut -d= -f2- | tr -d '"')"
if [ -n "$GH_TOKEN_FILE" ]; then
  if [ ! -r "$GH_TOKEN_FILE" ]; then echo "GH_TOKEN_FILE no legible para flota $FLEET" >&2; exit 1; fi
  GHT="$(cat "$GH_TOKEN_FILE")"
  [ -n "$GHT" ] || { echo "GH_TOKEN_FILE vacío para flota $FLEET" >&2; exit 1; }
else
  GHT="$(grep -oP 'manolormz:\K[^@]+' "$HOME/.git-credentials" 2>/dev/null)"
fi
GEMINI_API_KEY=""; [ -f "$LCDIR/gemini.env" ] && . "$LCDIR/gemini.env"
mkdir -p "$BASE/logs"
LOG="$BASE/logs/pending-$(date +%s%N).log"
if [ "$RUNNER" = "codex" ] && [ -z "$SANDBOX" ]; then
  echo "AVISO: flota $FLEET sin SANDBOX; usando modo legado sin sandbox/approvals y token global si no se definió GH_TOKEN_FILE." >>"$LOG"
elif [ "$RUNNER" = "codex" ]; then
  [ "$SANDBOX" = "workspace-write" ] || { echo "SANDBOX inválido para flota $FLEET: use workspace-write" >&2; exit 1; }
  case "$NETWORK" in 0|1) ;; *) echo "NETWORK inválido para flota $FLEET: use 0 o 1" >&2; exit 1 ;; esac
fi
if [ "$RUNNER" = "codex" ] && [ -z "$GH_TOKEN_FILE" ]; then
  echo "AVISO: flota $FLEET sin GH_TOKEN_FILE; se usa el token global de ~/.git-credentials por compatibilidad." >>"$LOG"
fi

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
export PX GHT CODEX wt MISSION REPOD BASE id RUNNER GEMINI_API_KEY SANDBOX NETWORK LOG
setsid bash -c '
  if [ "$RUNNER" = "gemini" ]; then
    cd "$wt" && env PROXY_URL="$PX" HTTPS_PROXY="$PX" GH_TOKEN="$GHT" GITHUB_TOKEN="$GHT" GEMINI_API_KEY="$GEMINI_API_KEY" \
      gemini --yolo -p "$(cat "$MISSION")" >"$BASE/logs/$id.log" 2>&1
  else
    env PROXY_URL="$PX" GH_TOKEN="$GHT" GITHUB_TOKEN="$GHT" \
      if [ -z "$SANDBOX" ]; then
        "$CODEX" exec --dangerously-bypass-approvals-and-sandbox --skip-git-repo-check \
          -c tools.web_search=true -C "$wt" "$(cat "$MISSION")" >>"$LOG" 2>&1
      else
        codex_args=(exec -s "$SANDBOX" -c "sandbox_workspace_write.network_access=$NETWORK" --skip-git-repo-check -C "$wt")
        [ "$NETWORK" = "1" ] && codex_args+=(-c tools.web_search=true)
        "$CODEX" "${codex_args[@]}" "$(cat "$MISSION")" >>"$LOG" 2>&1
      fi
  fi
  git -C "$REPOD" worktree remove --force "$wt" 2>/dev/null || rm -rf "$wt"
  git -C "$REPOD" worktree prune 2>/dev/null
' </dev/null >/dev/null 2>&1 &
exit 0
