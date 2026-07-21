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
UP_URL="http://127.0.0.1:${UP_PORT}/"
UP_STATS="http://127.0.0.1:${UP_PORT}/"   # returns 200; jq parse fails -> masked defaults to 0

# The auto-start paths must never touch the real Docker daemon or the real
# proxy, so they run with a PATH holding stubs only: a docker that fails its
# `docker info` probe, and a piihole that brings up a stand-in health endpoint.
AUTOSTART_PORT=8797
AUTOSTART_URL="http://127.0.0.1:${AUTOSTART_PORT}/"
STUB_DIR="$(mktemp -d)"
NOSTART_DIR="$(mktemp -d)"
trap 'kill "$UP_PID" 2>/dev/null; pkill -f "http.server ${AUTOSTART_PORT}" 2>/dev/null; rm -rf "$STUB_DIR" "$NOSTART_DIR"' EXIT

for dir in "$STUB_DIR" "$NOSTART_DIR"; do
  printf '#!/usr/bin/env bash\nexit 1\n' > "$dir/docker"
  chmod +x "$dir/docker"
done
printf '#!/usr/bin/env bash\nexec python3 -m http.server %s --bind 127.0.0.1\n' "$AUTOSTART_PORT" > "$STUB_DIR/piihole"
chmod +x "$STUB_DIR/piihole"

sleep 0.5

# 1. proxy up -> "active" notice
out="$(PIIHOLE_HEALTH_URL="$UP_URL" PIIHOLE_STATS_URL="$UP_STATS" ANTHROPIC_BASE_URL="" "$BASH_BIN" "$SS")"
if printf '%s' "$out" | jq -re '.systemMessage' 2>/dev/null | grep -qi "active"; then pass "active notice when up"; else bad "active notice when up"; fi

# 2. proxy down + base points at proxy + auto-start disabled -> WARNING
out="$(PIIHOLE_HEALTH_URL="$DOWN_URL" ANTHROPIC_BASE_URL="http://127.0.0.1:8055" PIIHOLE_AUTOSTART=0 "$BASH_BIN" "$SS")"
if printf '%s' "$out" | jq -re '.systemMessage' 2>/dev/null | grep -qi "WARNING"; then pass "warns when configured but down and auto-start off"; else bad "warns when configured but down and auto-start off"; fi

# 3. proxy down + no base -> silent
out="$(PIIHOLE_HEALTH_URL="$DOWN_URL" ANTHROPIC_BASE_URL="" "$BASH_BIN" "$SS")"
if [ -z "$out" ]; then pass "silent when down and unconfigured"; else bad "silent when down and unconfigured"; fi

# 4. proxy down + base points at proxy -> auto-started, then "active"
out="$(PATH="$STUB_DIR:/usr/bin:/bin" PIIHOLE_HEALTH_URL="$AUTOSTART_URL" PIIHOLE_STATS_URL="$AUTOSTART_URL" ANTHROPIC_BASE_URL="http://127.0.0.1:8055" "$BASH_BIN" "$SS")"
if printf '%s' "$out" | jq -re '.systemMessage' 2>/dev/null | grep -qi "active"; then pass "auto-starts the proxy when configured but down"; else bad "auto-starts the proxy when configured but down"; fi

# 5. auto-start wanted but nothing can start it -> WARNING naming the daemon
out="$(PATH="$NOSTART_DIR:/usr/bin:/bin" PIIHOLE_HEALTH_URL="$DOWN_URL" ANTHROPIC_BASE_URL="http://127.0.0.1:8055" "$BASH_BIN" "$SS")"
msg="$(printf '%s' "$out" | jq -re '.systemMessage' 2>/dev/null)"
if printf '%s' "$msg" | grep -qi "WARNING" && printf '%s' "$msg" | grep -qi "Docker daemon"; then pass "warns when auto-start has no way to start the proxy"; else bad "warns when auto-start has no way to start the proxy"; fi

exit $fail
