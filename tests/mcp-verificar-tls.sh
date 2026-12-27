#!/bin/sh
# Fixtures only: no network or access to server files.
set -eu
root=$(CDPATH='' cd "$(dirname "$0")/.." && pwd)
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
cat > "$tmp/curl" <<'MOCK'
#!/bin/sh
set -eu
[ "$1" = -q ] || exit 90
while [ "$#" -gt 0 ]; do
  case "$1" in
    -k|--insecure) exit 91 ;;
    -D) shift; headers=$1 ;;
    -o) shift; body=$1 ;;
    https://example.invalid/*) url=$1 ;;
  esac
  shift
done
base=https://example.invalid/lc-mcp
: > "$headers"
: > "$body"
case "$url" in
  */oauth-protected-resource/lc-mcp/mcp)
    [ "$MODE" != tls ] || exit 60
    if [ "$MODE" = missing ]; then printf 404; exit; fi
    printf '{"resource":"%s/mcp","authorization_servers":["%s"]}' "$base" "$base" > "$body"
    printf 200 ;;
  */oauth-protected-resource/lc-mcp)
    printf '{"resource":"%s/mcp","authorization_servers":["%s"]}' "$base" "$base" > "$body"
    printf 200 ;;
  */oauth-authorization-server/lc-mcp)
    issuer=$base
    [ "$MODE" != badissuer ] || issuer=https://wrong.invalid
    printf '{"issuer":"%s","authorization_endpoint":"%s/authorize","token_endpoint":"%s/token","registration_endpoint":"%s/register","code_challenge_methods_supported":["S256"]}' "$issuer" "$base" "$base" "$base" > "$body"
    if [ "$MODE" = html ]; then echo '<html>private-canary</html>' > "$body"; fi
    printf 200 ;;
  */lc-mcp/mcp)
    [ "$MODE" = noheader ] || echo 'WWW-Authenticate: Bearer resource_metadata="private-canary"' > "$headers"
    printf 401 ;;
  */) [ "$MODE" != root_tls ] || exit 60; printf 302 ;;
  *) exit 92 ;;
esac
MOCK
chmod 700 "$tmp/curl"
export PATH="$tmp:$PATH"
for mode in good tls missing badissuer html noheader root_tls; do
  rc=0
  MODE=$mode sh "$root/deploy/mcp_verificar.sh" --public example.invalid > "$tmp/out" || rc=$?
  case "$mode" in
    good) [ "$rc" = 0 ] && [ "$(grep -c '^OK' "$tmp/out")" = 5 ] || exit 1 ;;
    *) [ "$rc" = 1 ] && grep -q '^FAIL' "$tmp/out" || exit 1 ;;
  esac
  if grep -q private-canary "$tmp/out"; then exit 1; fi
  echo "OK $mode"
done
