#!/usr/bin/env bash
set -uo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
GUARD="$ROOT/plugin/scripts/dlp-guard.sh"
BASH_BIN="$(command -v bash)"
DOWN_URL="http://127.0.0.1:1/health"   # connection refused, curl -m 1 fails fast
fail=0
pass() { echo "ok - $1"; }
bad()  { echo "FAIL - $1"; fail=1; }

# Start a stand-in "proxy up" server on an ephemeral fixed port
UP_PORT=8799
python3 -m http.server "$UP_PORT" --bind 127.0.0.1 >/dev/null 2>&1 &
UP_PID=$!
trap 'kill "$UP_PID" 2>/dev/null' EXIT
sleep 0.5
UP_URL="http://127.0.0.1:${UP_PORT}/"

LAST_RC=0
run() { # $1=health_url ; stdin=prompt json
  PIIHOLE_HEALTH_URL="$1" "$BASH_BIN" "$GUARD"
  LAST_RC=$?
}
json() { jq -nc --arg p "$1" '{prompt:$p}'; }

# 1. secret + proxy down -> block, and the full secret is NOT echoed
secret='sk-ant-abcdef0123456789XYZ'
out="$(json "please use $secret now" | run "$DOWN_URL")"
if printf '%s' "$out" | jq -e '.decision=="block"' >/dev/null 2>&1; then pass "blocks secret when proxy down"; else bad "blocks secret when proxy down"; fi
if printf '%s' "$out" | grep -q "$secret"; then bad "reason must not contain the full secret"; else pass "reason omits full secret"; fi

# exit code must always be 0 (fail-open contract: never block via nonzero exit)
if [ "$LAST_RC" -eq 0 ]; then pass "exit 0 even when blocking"; else bad "exit 0 even when blocking"; fi

# 2. clean prompt + proxy down -> no output
out="$(json "refactor the parser to v1.2.3" | run "$DOWN_URL")"
if [ -z "$out" ]; then pass "clean prompt passes"; else bad "clean prompt passes"; fi
if [ "$LAST_RC" -eq 0 ]; then pass "exit 0 on clean prompt"; else bad "exit 0 on clean prompt"; fi

# 2b. innocent hyphenated slug must NOT be mistaken for a secret (word-boundary guard)
out="$(json "clone the flask-python-tutorial-2024 repo and run the task-management-app-backend" | run "$DOWN_URL")"
if [ -z "$out" ]; then pass "hyphenated slug does not false-positive"; else bad "hyphenated slug does not false-positive"; fi

# 2c. capitalized password assignment must be caught (case-insensitive, matches Python (?i))
for pw in "Password=hunter2secret" "PASSWORD: topSecret1"; do
  out="$(json "config: $pw" | run "$DOWN_URL")"
  if printf '%s' "$out" | jq -e '.decision=="block"' >/dev/null 2>&1; then pass "detects '$pw'"; else bad "detects '$pw'"; fi
done

# 3. secret + proxy up -> silent (proxy handles it)
out="$(json "use $secret" | run "$UP_URL")"
if [ -z "$out" ]; then pass "silent when proxy up"; else bad "silent when proxy up"; fi

# 4. degrade: no jq/curl on PATH -> exit 0, no block
out="$(json "use $secret" | PATH= "$BASH_BIN" "$GUARD" 2>/dev/null)"
if [ -z "$out" ]; then pass "degrades safely with empty PATH"; else bad "degrades safely with empty PATH"; fi

# 5. one case per secret family (all with proxy down)
declare -A fam=(
  [api_key]='sk-abcdefghij0123456789'
  [gh_token]='ghp_abcdefghijklmnopqrst1234'
  [gh_pat]='github_pat_abcdefghij_klmnopqrstuvwxyz01'
  [aws]='AKIAIOSFODNN7EXAMPLE'
  [jwt]='eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.dBjftJeZ4CVP-mB92K27uhbUJU1p1r'
  [password]='password=hunter2secret'
)
for name in "${!fam[@]}"; do
  out="$(json "here: ${fam[$name]} end" | run "$DOWN_URL")"
  if printf '%s' "$out" | jq -e '.decision=="block"' >/dev/null 2>&1; then pass "detects $name"; else bad "detects $name"; fi
done

exit $fail
