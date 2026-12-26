#!/usr/bin/env bash
# Launcher genérico de flota persistente (soporta codex y gemini, y misión parametrizable).
# Cada corrida: clon base + git WORKTREE aislado por agente, lanza UN agente con la misión,
# y al terminar BORRA su worktree -> el disco se autolimita a los agentes vivos.
#
# Conf del fleet (/etc/launch-control/fleets/<fleet>.conf):
#   PROJECT, REPO (owner/repo), BRANCH (default main), MATCH (= $HOME/fleets/<PROJECT>),
#   MISSION_FILE (default persistent-fix.md), RUNNER (codex | gemini, default codex).
#   SANDBOX=read-only|workspace-write, NETWORK=0|1 son obligatorios para Codex.
#   GH_TOKEN_FILE debe tener modo 600; por defecto REPO implica credencial obligatoria.
set -uo pipefail
export HOME="${LC_HOME:-/home/atalaya}"
FLEET="${1:?uso: persistent-fleet.sh <fleet>}"
LCDIR="${LC_LAUNCH_CONTROL_DIR:-/etc/launch-control}"
CONF="$LCDIR/fleets/$FLEET.conf"
if [ ! -f "$CONF" ]; then printf 'LC_ALERT|crit|%s|unsafe_config|falta configuración de flota\n' "$FLEET" >&2; exit 1; fi
PROJECT="$FLEET"; REPO=""; BRANCH="main"; MISSION_FILE="persistent-fix.md"; RUNNER="codex"
SANDBOX=""; NETWORK=""; GH_TOKEN_FILE=""; GH_TOKEN_REQUIRED=""
# shellcheck disable=SC1090
. "$CONF"
alert_fail(){ local kind="$1" message="$2"; printf 'LC_ALERT|crit|%s|%s|%s\n' "$FLEET" "$kind" "$message" >&2; exit 1; }
if [ "$RUNNER" = codex ]; then
  [ "$SANDBOX" = read-only ] || [ "$SANDBOX" = workspace-write ] || alert_fail unsafe_config "SANDBOX ausente o inválido"
  case "$NETWORK" in 0) NETWORK_BOOL=false;; 1) NETWORK_BOOL=true;; *) alert_fail unsafe_config "NETWORK ausente o inválido";; esac
  case "$GH_TOKEN_REQUIRED" in ''|0|1) ;; *) alert_fail unsafe_config "GH_TOKEN_REQUIRED inválido";; esac
fi
[ -n "$REPO" ] || { [ "$RUNNER" = codex ] && alert_fail unsafe_config "falta REPO"; echo "falta REPO en $CONF" >&2; exit 1; }
CODEX="${LC_CODEX_BIN:-$HOME/.local/bin/codex}"
MISSION="${LC_MISSIONS_DIR:-/opt/launch-control/missions}/$MISSION_FILE"
BASE="$HOME/fleets/$PROJECT"; REPOD="$BASE/repo"
PX="$(grep -E '^PROXY_URL=' "$HOME/atalaya/.env" 2>/dev/null | head -1 | cut -d= -f2- | tr -d '"')"
GHT=""
if [ "$RUNNER" = codex ]; then
  if [ -n "$GH_TOKEN_FILE" ]; then
    [ -f "$GH_TOKEN_FILE" ] && [ -r "$GH_TOKEN_FILE" ] || alert_fail github_credential "GH_TOKEN_FILE no existe o no es legible"
    mode="$(stat -c '%a' "$GH_TOKEN_FILE" 2>/dev/null)" || alert_fail github_credential "no se pudo verificar modo de GH_TOKEN_FILE"
    [ "$mode" = 600 ] || alert_fail github_credential "GH_TOKEN_FILE debe tener modo 600"
    GHT="$(cat "$GH_TOKEN_FILE")"; [ -n "$GHT" ] || alert_fail github_credential "GH_TOKEN_FILE vacío"
  elif [ "$GH_TOKEN_REQUIRED" = 1 ] || { [ -z "$GH_TOKEN_REQUIRED" ] && [ -n "$REPO" ]; }; then
    alert_fail github_credential "esta flota requiere GH_TOKEN_FILE válido"
  fi
fi
GEMINI_API_KEY=""; [ -f "$LCDIR/gemini.env" ] && . "$LCDIR/gemini.env"
mkdir -p "$BASE/logs"
LOG="$BASE/logs/pending-$(date +%s%N).log"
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
export PX GHT CODEX wt MISSION REPOD BASE id RUNNER GEMINI_API_KEY SANDBOX NETWORK NETWORK_BOOL LOG
setsid bash -c '
  if [ "$RUNNER" = "gemini" ]; then
    cd "$wt" && env PROXY_URL="$PX" HTTPS_PROXY="$PX" GH_TOKEN="$GHT" GITHUB_TOKEN="$GHT" GEMINI_API_KEY="$GEMINI_API_KEY" \
      gemini --yolo -p "$(cat "$MISSION")" >"$BASE/logs/$id.log" 2>&1
  else
    env PROXY_URL="$PX" GH_TOKEN="$GHT" GITHUB_TOKEN="$GHT" \
      "$CODEX" exec --ignore-user-config -s "$SANDBOX" -c "sandbox_workspace_write.network_access=$NETWORK_BOOL" \
      --skip-git-repo-check -C "$wt" "$(cat "$MISSION")" >>"$LOG" 2>&1
  fi
  git -C "$REPOD" worktree remove --force "$wt" 2>/dev/null || rm -rf "$wt"
  git -C "$REPOD" worktree prune 2>/dev/null
' </dev/null >/dev/null 2>&1 &
exit 0
