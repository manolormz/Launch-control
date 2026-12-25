#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
mkdir -p "$TMP/bin" "$TMP/lc/fleets" "$TMP/missions"
printf 'test mission\n' >"$TMP/missions/test.md"
cat >"$TMP/bin/git" <<'MOCK'
#!/usr/bin/env bash
case "$1" in
  clone) mkdir -p "${@: -1}/.git";;
  -C)
    shift 2
    if [ "$1" = worktree ]; then
      shift
      if [ "$1" = add ]; then mkdir -p "${@: -2:1}"; fi
    fi
    ;;
esac
exit 0
MOCK
cat >"$TMP/bin/codex" <<'MOCK'
#!/usr/bin/env bash
printf '%s\n' "$*" >>"$CODEX_ARGS"
printf 'GH_TOKEN=%s GITHUB_TOKEN=%s\n' "${GH_TOKEN-unset}" "${GITHUB_TOKEN-unset}" >>"$CODEX_ENV"
touch "$CODEX_CALLED"
MOCK
cat >"$TMP/bin/gh" <<'MOCK'
#!/usr/bin/env bash
echo fake-global-token
touch "$GH_CALLED"
MOCK
chmod +x "$TMP/bin/git" "$TMP/bin/codex" "$TMP/bin/gh"
run_launcher(){
  local name="$1" sandbox="$2" network="$3" repo="${4:-owner/repo}" required="${5:-0}"
  local home="$TMP/home-$name"; mkdir -p "$home"
  printf 'sandbox_mode = "danger-full-access"\n' >"$home/config.toml"
  printf 'PROJECT=demo\nREPO=%s\nGH_TOKEN_REQUIRED=%s\nMISSION_FILE=test.md\nSANDBOX=%s\nNETWORK=%s\n' "$repo" "$required" "$sandbox" "$network" >"$TMP/lc/fleets/demo.conf"
  rm -f "$TMP/called-$name" "$TMP/args-$name" "$TMP/env-$name"
  set +e
  LC_HOME="$home" LC_LAUNCH_CONTROL_DIR="$TMP/lc" LC_MISSIONS_DIR="$TMP/missions" LC_CODEX_BIN="$TMP/bin/codex" \
    CODEX_ARGS="$TMP/args-$name" CODEX_ENV="$TMP/env-$name" CODEX_CALLED="$TMP/called-$name" GH_CALLED="$TMP/gh-called" \
    PATH="$TMP/bin:$PATH" GH_TOKEN=ambient-gh GITHUB_TOKEN=ambient-github \
    bash "$ROOT/launchers/persistent-fleet.sh" demo 2>"$TMP/err-$name"
  local rc=$?
  set -e
  printf '%s' "$rc"
}
wait_called(){ for _ in {1..100}; do [ -f "$1" ] && return 0; sleep .02; done; return 1; }
rc="$(run_launcher no-sandbox '' 0)"
[ "$rc" != 0 ] && [ ! -e "$TMP/called-no-sandbox" ]
grep -Fq 'LC_ALERT|crit|demo|unsafe_config|' "$TMP/err-no-sandbox"
for bit in 0 1; do
  rc="$(run_launcher network-$bit workspace-write "$bit")"
  [ "$rc" = 0 ]; wait_called "$TMP/called-network-$bit"
  if [ "$bit" = 0 ]; then expected=false; else expected=true; fi
  grep -q "sandbox_workspace_write.network_access=$expected" "$TMP/args-network-$bit" || { cat "$TMP/err-network-$bit"; cat "$TMP/args-network-$bit" 2>/dev/null || true; exit 1; }
  grep -q -- '--ignore-user-config' "$TMP/args-network-$bit"
  grep -q -- '-s workspace-write' "$TMP/args-network-$bit"
  ! grep -q -- '--dangerously-bypass-approvals-and-sandbox' "$TMP/args-network-$bit"
  grep -q 'GH_TOKEN= GITHUB_TOKEN=' "$TMP/env-network-$bit"
done
for invalid in absent bad; do
  network=bad; [ "$invalid" = absent ] && network=''
  rc="$(run_launcher network-$invalid workspace-write "$network")"
  [ "$rc" != 0 ] && [ ! -e "$TMP/called-network-$invalid" ]
  grep -Fq 'LC_ALERT|crit|demo|unsafe_config|' "$TMP/err-network-$invalid"
done
rc="$(run_launcher token-absent workspace-write 0)"
[ "$rc" = 0 ]; wait_called "$TMP/called-token-absent"
grep -q 'GH_TOKEN= GITHUB_TOKEN=' "$TMP/env-token-absent"
[ ! -e "$TMP/gh-called" ]
rc="$(run_launcher token-required workspace-write 0 owner/repo 1)"
[ "$rc" != 0 ] && [ ! -e "$TMP/called-token-required" ]
grep -Fq 'LC_ALERT|crit|demo|github_credential|' "$TMP/err-token-required"
echo 'ok: persistent fleet security checks passed'
