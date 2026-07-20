#!/usr/bin/env bash
# What the README GIF shows. Assumes run.sh has the proxy and the stand-in
# upstream already listening. Every value below is real: the "leaving your
# machine" line is printed by the upstream from the body it received.
set -euo pipefail

BOLD=$'\033[1m'; DIM=$'\033[2m'; RED=$'\033[31m'; GREEN=$'\033[92m'; OFF=$'\033[0m'
PROMPT='Please email Marie Lefevre at marie.lefevre@acme.fr about the incident, her key sk-ant-api03-Xk9dQ2mPvT4wR7nB is leaked and the box is 203.0.113.42.'
UPSTREAM_LOG="${PIIHOLE_DEMO_LOG:?PIIHOLE_DEMO_LOG must point at the upstream log}"

printf '%s\n' "${BOLD}your prompt${OFF}"
printf '%s\n\n' "${RED}${PROMPT}${OFF}"

sleep 1

REPLY=$(curl -s -X POST http://127.0.0.1:8055/v1/messages \
  -H 'content-type: application/json' -H 'x-api-key: demo' \
  -d "$(python3 -c 'import json,sys; print(json.dumps({"model":"claude-opus-4-8","max_tokens":128,"messages":[{"role":"user","content":sys.argv[1]}]}))' "$PROMPT")" \
  | python3 -c 'import json,sys; print(json.load(sys.stdin)["content"][0]["text"])')

sleep 1

printf '%s\n' "${BOLD}what left your machine${OFF}"
printf '%s\n\n' "${GREEN}$(sed -e 's/\x1b\[[0-9;]*m//g' "$UPSTREAM_LOG" | tail -1)${OFF}"

sleep 1

printf '%s\n' "${BOLD}the reply you get back${OFF}"
printf '%s\n' "${RED}${REPLY}${OFF}"
