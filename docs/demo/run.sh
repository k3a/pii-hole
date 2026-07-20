#!/usr/bin/env bash
# Regenerates docs/demo/demo.gif from docs/demo/demo.tape.
#
# Needs vhs and ttyd on PATH (https://github.com/charmbracelet/vhs), plus the
# project venv with the spaCy models installed (make install models).
#
# The recording talks to a stand-in upstream rather than api.anthropic.com, so
# it needs no API key and spends nothing. The anonymization itself is the real
# code path.
set -euo pipefail

cd "$(dirname "$0")/../.."
PY=.venv/bin/python
WORK=$(mktemp -d)
export PIIHOLE_DEMO_LOG="$WORK/upstream.log"

cleanup() {
  for port in 9999 8055; do
    pid=$(ss -lptn "sport = :$port" 2>/dev/null | grep -oP 'pid=\K[0-9]+' | head -1) || true
    [ -n "${pid:-}" ] && kill "$pid" 2>/dev/null || true
  done
  rm -rf "$WORK"
}
trap cleanup EXIT

setsid nohup "$PY" -m uvicorn docs.demo.fake_upstream:app --port 9999 \
  --log-level error > "$PIIHOLE_DEMO_LOG" 2>&1 < /dev/null &
sleep 2

PIIHOLE_UPSTREAM=http://127.0.0.1:9999 PIIHOLE_DB_PATH="$WORK/demo.db" \
  setsid nohup .venv/bin/piihole serve > "$WORK/proxy.log" 2>&1 < /dev/null &

echo "waiting for the detector to load its models..."
for _ in $(seq 1 90); do
  curl -sf -o /dev/null http://127.0.0.1:8055/health && break
  sleep 2
done
curl -sf -o /dev/null http://127.0.0.1:8055/health || { echo "proxy never came up"; exit 1; }

# Warm the request path so the recording does not capture first-call latency.
PIIHOLE_DEMO_LOG="$PIIHOLE_DEMO_LOG" docs/demo/demo.sh > /dev/null
: > "$PIIHOLE_DEMO_LOG"

vhs docs/demo/demo.tape
echo "wrote docs/demo/demo.gif"
