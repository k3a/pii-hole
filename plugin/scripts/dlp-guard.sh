#!/usr/bin/env bash
set -uo pipefail

command -v jq >/dev/null 2>&1 || exit 0
command -v curl >/dev/null 2>&1 || exit 0

PORT="${PIIHOLE_PORT:-8055}"
HEALTH_URL="${PIIHOLE_HEALTH_URL:-http://127.0.0.1:${PORT}/health}"
BASE="${ANTHROPIC_BASE_URL:-}"

if curl -sf -m 1 "$HEALTH_URL" >/dev/null 2>&1; then
  exit 0
fi

case "$BASE" in
  *"127.0.0.1:${PORT}"*|*"localhost:${PORT}"*)
    reason="pii-hole: ANTHROPIC_BASE_URL points at the proxy but it is not answering. Prompt held so nothing leaves unprotected. Retry in a few seconds, or run /piihole:status."
    jq -nc --arg r "$reason" '{decision:"block", reason:$r}'
    exit 0
    ;;
esac

input="$(cat)"
prompt="$(printf '%s' "$input" | jq -r '.prompt // ""' 2>/dev/null)"
[ -n "$prompt" ] || exit 0

patterns=(
  '\bsk-[A-Za-z0-9_-]{16,}'
  '\bgh[pousr]_[A-Za-z0-9]{20,}'
  '\bgithub_pat_[A-Za-z0-9_]{20,}'
  '\bAKIA[0-9A-Z]{16}'
  '\beyJ[A-Za-z0-9_-]+\.eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+'
  '\bpassword[[:space:]]*[=:][[:space:]]*[^[:space:]]+'
)
labels=("API key" "GitHub token" "GitHub PAT" "AWS access key" "JWT" "password")
flags=("-oE" "-oE" "-oE" "-oE" "-oE" "-oiE")

i=0
for pat in "${patterns[@]}"; do
  match="$(printf '%s' "$prompt" | grep "${flags[$i]}" "$pat" | head -n1 || true)"
  if [ -n "$match" ]; then
    preview="${match:0:4}…"
    reason="pii-hole: possible ${labels[$i]} (${preview}) detected in your prompt while the anonymizing proxy is not running. Start it with /piihole:start and set ANTHROPIC_BASE_URL, or rephrase to remove the secret."
    jq -nc --arg r "$reason" '{decision:"block", reason:$r}'
    exit 0
  fi
  i=$((i+1))
done

exit 0
