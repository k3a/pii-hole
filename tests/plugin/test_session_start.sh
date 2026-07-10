#!/usr/bin/env bash
set -uo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
SS="$ROOT/plugin/scripts/session-start.sh"
BASH_BIN="$(command -v bash)"
DOWN_URL="http://127.0.0.1:1/health"
fail=0
pass() { echo "ok - $1"; }
bad()  { echo "FAIL - $1"; fail=1; }

UP_PORT=8798
python3 -m http.server "$UP_PORT" --bind 127.0.0.1 >/dev/null 2>&1 &
UP_PID=$!
trap 'kill "$UP_PID" 2>/dev/null' EXIT
sleep 0.5
UP_URL="http://127.0.0.1:${UP_PORT}/"
UP_STATS="http://127.0.0.1:${UP_PORT}/"   # returns 200; jq parse fails -> masked defaults to 0

# 1. proxy up -> "active" notice
out="$(PIIHOLE_HEALTH_URL="$UP_URL" PIIHOLE_STATS_URL="$UP_STATS" ANTHROPIC_BASE_URL="" "$BASH_BIN" "$SS")"
if printf '%s' "$out" | jq -re '.systemMessage' 2>/dev/null | grep -qi "active"; then pass "active notice when up"; else bad "active notice when up"; fi

# 2. proxy down + base points at proxy -> WARNING
out="$(PIIHOLE_HEALTH_URL="$DOWN_URL" ANTHROPIC_BASE_URL="http://127.0.0.1:8055" "$BASH_BIN" "$SS")"
if printf '%s' "$out" | jq -re '.systemMessage' 2>/dev/null | grep -qi "WARNING"; then pass "warns when configured but down"; else bad "warns when configured but down"; fi

# 3. proxy down + no base -> silent
out="$(PIIHOLE_HEALTH_URL="$DOWN_URL" ANTHROPIC_BASE_URL="" "$BASH_BIN" "$SS")"
if [ -z "$out" ]; then pass "silent when down and unconfigured"; else bad "silent when down and unconfigured"; fi

exit $fail
