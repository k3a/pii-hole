#!/usr/bin/env bash
set -uo pipefail

command -v jq >/dev/null 2>&1 || exit 0
command -v curl >/dev/null 2>&1 || exit 0

PORT="${PIIHOLE_PORT:-8055}"
HEALTH_URL="${PIIHOLE_HEALTH_URL:-http://127.0.0.1:${PORT}/health}"
STATS_URL="${PIIHOLE_STATS_URL:-http://127.0.0.1:${PORT}/api/stats}"
BASE="${ANTHROPIC_BASE_URL:-}"

emit() {
  jq -nc --arg ctx "$1" --arg sys "$1" \
    '{hookSpecificOutput:{hookEventName:"SessionStart",additionalContext:$ctx},systemMessage:$sys}'
}

if curl -sf -m 1 "$HEALTH_URL" >/dev/null 2>&1; then
  masked="$(curl -sf -m 1 "$STATS_URL" 2>/dev/null | jq -r '((.total_events // 0) - (.failures // 0))' 2>/dev/null || echo 0)"
  [ -n "$masked" ] || masked=0
  emit "pii-hole active · ${masked} values masked so far"
  exit 0
fi

case "$BASE" in
  *"127.0.0.1:${PORT}"*|*"localhost:${PORT}"*)
    emit "pii-hole WARNING: ANTHROPIC_BASE_URL points at the proxy but it is not running. Start it with /piihole:start."
    ;;
esac
exit 0
