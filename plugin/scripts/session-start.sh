#!/usr/bin/env bash
set -uo pipefail

command -v jq >/dev/null 2>&1 || exit 0
command -v curl >/dev/null 2>&1 || exit 0

PORT="${PIIHOLE_PORT:-8055}"
HEALTH_URL="${PIIHOLE_HEALTH_URL:-http://127.0.0.1:${PORT}/health}"
STATS_URL="${PIIHOLE_STATS_URL:-http://127.0.0.1:${PORT}/api/stats}"
BASE="${ANTHROPIC_BASE_URL:-}"
AUTOSTART="${PIIHOLE_AUTOSTART:-1}"
IMAGE="ghcr.io/jeremiesamson/pii-hole"

emit() {
  jq -nc --arg ctx "$1" --arg sys "$1" \
    '{hookSpecificOutput:{hookEventName:"SessionStart",additionalContext:$ctx},systemMessage:$sys}'
}

healthy() { curl -sf -m 1 "$HEALTH_URL" >/dev/null 2>&1; }

emit_active() {
  masked="$(curl -sf -m 5 "$STATS_URL" 2>/dev/null | jq -r '((.total_events // 0) - (.failures // 0))' 2>/dev/null || echo 0)"
  [ -n "$masked" ] || masked=0
  emit "pii-hole active · ${masked} values masked so far"
}

if healthy; then
  emit_active
  exit 0
fi

case "$BASE" in
  *"127.0.0.1:${PORT}"*|*"localhost:${PORT}"*) ;;
  *) exit 0 ;;
esac

if [ "$AUTOSTART" = "0" ]; then
  emit "pii-hole WARNING: ANTHROPIC_BASE_URL points at the proxy but it is not running. Start it with /piihole:start."
  exit 0
fi

docker_up() { command -v docker >/dev/null 2>&1 && timeout 3 docker info >/dev/null 2>&1; }

started=""
if docker_up && docker ps -a --format '{{.Names}}' 2>/dev/null | grep -qx piihole; then
  timeout 10 docker start piihole >/dev/null 2>&1 && started="docker container"
elif command -v piihole >/dev/null 2>&1; then
  nohup piihole serve >/tmp/piihole.log 2>&1 &
  started="piihole serve"
elif docker_up; then
  img=""
  docker image inspect piihole >/dev/null 2>&1 && img="piihole"
  [ -z "$img" ] && docker image inspect "$IMAGE" >/dev/null 2>&1 && img="$IMAGE"
  if [ -n "$img" ]; then
    # Only bind the allowlist when it already exists: letting Docker create the
    # path would leave a root-owned directory in the user's ~/.config.
    allowlist_mount=""
    [ -d "$HOME/.config/piihole" ] && allowlist_mount="-v $HOME/.config/piihole:/root/.config/piihole:ro"
    timeout 15 docker run -d --name piihole --restart unless-stopped \
      -p "127.0.0.1:${PORT}:8055" -v piihole-data:/data $allowlist_mount "$img" >/dev/null 2>&1 && started="docker run"
  fi
fi

if [ -z "$started" ]; then
  if command -v docker >/dev/null 2>&1 && ! docker_up; then
    emit "pii-hole WARNING: ANTHROPIC_BASE_URL points at the proxy but the Docker daemon is not running. Start it (sudo systemctl start docker), then run /piihole:start."
  else
    emit "pii-hole WARNING: ANTHROPIC_BASE_URL points at the proxy but it is not running and could not be started automatically. Run /piihole:start."
  fi
  exit 0
fi

for _ in $(seq 1 15); do
  healthy && { emit_active; exit 0; }
  sleep 1
done

emit "pii-hole starting (${started}), prompts are held until it is ready."
exit 0
