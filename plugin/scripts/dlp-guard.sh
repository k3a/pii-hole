#!/usr/bin/env bash
set -uo pipefail

command -v jq >/dev/null 2>&1 || exit 0
command -v curl >/dev/null 2>&1 || exit 0

PORT="${PIIHOLE_PORT:-8055}"
HEALTH_URL="${PIIHOLE_HEALTH_URL:-http://127.0.0.1:${PORT}/health}"

if curl -sf -m 1 "$HEALTH_URL" >/dev/null 2>&1; then
  exit 0
fi

input="$(cat)"
prompt="$(printf '%s' "$input" | jq -r '.prompt // ""')"
[ -n "$prompt" ] || exit 0

patterns=(
  'sk-[A-Za-z0-9_-]{16,}'
  'gh[pousr]_[A-Za-z0-9]{20,}'
  'github_pat_[A-Za-z0-9_]{20,}'
  'AKIA[0-9A-Z]{16}'
  'eyJ[A-Za-z0-9_-]+\.eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+'
  'password[[:space:]]*[=:][[:space:]]*[^[:space:]]+'
)
labels=("API key" "GitHub token" "GitHub PAT" "AWS access key" "JWT" "password")

i=0
for pat in "${patterns[@]}"; do
  match="$(printf '%s' "$prompt" | grep -oE "$pat" | head -n1 || true)"
  if [ -n "$match" ]; then
    preview="${match:0:4}…"
    reason="pii-hole: possible ${labels[$i]} (${preview}) detected in your prompt while the anonymizing proxy is not running. Start it with /piihole:start and set ANTHROPIC_BASE_URL, or rephrase to remove the secret."
    jq -nc --arg r "$reason" '{decision:"block", reason:$r}'
    exit 0
  fi
  i=$((i+1))
done

exit 0
