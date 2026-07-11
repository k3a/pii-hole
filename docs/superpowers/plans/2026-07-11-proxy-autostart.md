# Proxy Auto-Start and Fail-Closed Guard Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** When `ANTHROPIC_BASE_URL` points at a pii-hole proxy that is not running, the plugin starts the proxy automatically at session start and blocks prompts with a clear message while it is unreachable, replacing the cryptic ECONNREFUSED.

**Architecture:** All changes live in the Claude Code plugin (`plugin/`) and docs. `session-start.sh` gains an auto-start ladder (existing Docker container → native binary → `docker run`) followed by a 15 s health poll. `dlp-guard.sh` gains a fail-closed branch that blocks the prompt when the proxy is configured but unreachable. README and the `/piihole:start` skill get a consistent `docker run` with `--name piihole --restart unless-stopped`.

**Tech Stack:** Bash hooks (jq, curl, docker), Claude Code plugin hooks (SessionStart, UserPromptSubmit), Markdown docs.

**Spec:** `docs/superpowers/specs/2026-07-11-proxy-autostart-design.md`

## Global Constraints

- Proxy port defaults to `8055`, overridable via `PIIHOLE_PORT`.
- Auto-start opt-out: `PIIHOLE_AUTOSTART=0` restores the current warning-only behaviour.
- Docker image name: `ghcr.io/jeremiesamson/pii-hole`; local image fallback name: `piihole`; container name: `piihole`.
- Published port must stay bound to loopback: `-p 127.0.0.1:<port>:8055`.
- No fail-open fallback to `api.anthropic.com`, ever.
- Hooks must never break the session: every failure path exits 0 (a `block` decision is emitted via JSON, not via exit code).
- The hooks are bash; there is no automated test harness for them. Each task ends with manual verification commands run from the repo root (`/home/jerem/claude-scripts/pii-hole`).

---

### Task 1: Fail-closed prompt guard in `dlp-guard.sh`

**Files:**
- Modify: `plugin/scripts/dlp-guard.sh:7-16`

**Interfaces:**
- Consumes: hook stdin JSON `{"prompt": "..."}` (UserPromptSubmit), env `ANTHROPIC_BASE_URL`, `PIIHOLE_PORT`, `PIIHOLE_HEALTH_URL`.
- Produces: on proxy-configured-but-down, stdout JSON `{"decision":"block","reason":"..."}` and exit 0. Behaviour when the proxy is up or not configured is unchanged.

- [ ] **Step 1: Add the fail-closed branch**

Replace lines 7-12 of `plugin/scripts/dlp-guard.sh`:

```bash
PORT="${PIIHOLE_PORT:-8055}"
HEALTH_URL="${PIIHOLE_HEALTH_URL:-http://127.0.0.1:${PORT}/health}"

if curl -sf -m 1 "$HEALTH_URL" >/dev/null 2>&1; then
  exit 0
fi
```

with:

```bash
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
```

The rest of the script (secret pattern scan) is unchanged: it still runs when the proxy is down and `ANTHROPIC_BASE_URL` does not point at it.

- [ ] **Step 2: Verify the three manual scenarios**

Proxy down + base URL pointing at it → block:

```bash
echo '{"prompt":"hello"}' | ANTHROPIC_BASE_URL=http://127.0.0.1:8055 PIIHOLE_PORT=8055 bash plugin/scripts/dlp-guard.sh
```

Expected: `{"decision":"block","reason":"pii-hole: ANTHROPIC_BASE_URL points at the proxy but it is not answering. ..."}` (assumes nothing listens on 8055; check with `curl -sf -m 1 http://127.0.0.1:8055/health` failing first).

Proxy down + base URL not set → secret scan still works:

```bash
echo '{"prompt":"my key is sk-abcdefghijklmnop1234"}' | ANTHROPIC_BASE_URL= bash plugin/scripts/dlp-guard.sh
```

Expected: `{"decision":"block","reason":"pii-hole: possible API key (sk-a…) detected ..."}`.

Proxy down + base URL not set + benign prompt → silent pass:

```bash
echo '{"prompt":"hello"}' | ANTHROPIC_BASE_URL= bash plugin/scripts/dlp-guard.sh; echo "exit=$?"
```

Expected: no output, `exit=0`.

- [ ] **Step 3: Commit**

```bash
git add plugin/scripts/dlp-guard.sh
git commit -m "feat(plugin): block prompts when configured proxy is unreachable"
```

---

### Task 2: Auto-start in `session-start.sh` and hook timeout

**Files:**
- Modify: `plugin/scripts/session-start.sh` (full rewrite below)
- Modify: `plugin/hooks/hooks.json:24` (SessionStart timeout 10 → 30)

**Interfaces:**
- Consumes: env `ANTHROPIC_BASE_URL`, `PIIHOLE_PORT`, `PIIHOLE_HEALTH_URL`, `PIIHOLE_STATS_URL`, `PIIHOLE_AUTOSTART`; proxy endpoints `/health` and `/api/stats`; `docker`, `piihole` binaries if present.
- Produces: SessionStart hook JSON (`hookSpecificOutput.additionalContext` + `systemMessage`). Messages relied on by docs (Task 3): `pii-hole active · N values masked so far`, `pii-hole starting (...), prompts are held until it is ready.`, and the two WARNING variants below.

- [ ] **Step 1: Rewrite `plugin/scripts/session-start.sh`**

Full new content:

```bash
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
  masked="$(curl -sf -m 1 "$STATS_URL" 2>/dev/null | jq -r '((.total_events // 0) - (.failures // 0))' 2>/dev/null || echo 0)"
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
    timeout 15 docker run -d --name piihole --restart unless-stopped \
      -p "127.0.0.1:${PORT}:8055" -v piihole-data:/data "$img" >/dev/null 2>&1 && started="docker run"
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
```

Notes locked in by the spec:
- The ladder order is: existing container → native binary → `docker run` from an image.
- `docker start` on an already-running container is a harmless no-op, so a proxy that is up but on a different port never gets touched (the `case` on `$BASE` guards the whole ladder anyway).
- Every `docker` call that can hang on a dead daemon is wrapped in `timeout`.
- The poll is 15 × 1 s; with the `timeout 10`/`timeout 15` on docker calls the worst case stays under the 30 s hook timeout.

- [ ] **Step 2: Raise the SessionStart hook timeout**

In `plugin/hooks/hooks.json`, change the SessionStart hook entry's `"timeout": 10` to `"timeout": 30`. The UserPromptSubmit entry keeps `"timeout": 5`.

- [ ] **Step 3: Verify the manual scenarios**

Opt-out keeps the old warning (no docker call at all):

```bash
PIIHOLE_AUTOSTART=0 ANTHROPIC_BASE_URL=http://127.0.0.1:8055 bash plugin/scripts/session-start.sh
```

Expected: JSON whose `systemMessage` is `pii-hole WARNING: ANTHROPIC_BASE_URL points at the proxy but it is not running. Start it with /piihole:start.`

Auto-start from the existing container (daemon up, container `piihole` stopped — create it first if needed):

```bash
docker run -d --name piihole --restart unless-stopped \
  -p 127.0.0.1:8055:8055 -v piihole-data:/data ghcr.io/jeremiesamson/pii-hole
docker stop piihole
```

```bash
time ANTHROPIC_BASE_URL=http://127.0.0.1:8055 bash plugin/scripts/session-start.sh
```

Expected: `pii-hole active · N values masked so far` (models cached: a few seconds), or `pii-hole starting (docker container), prompts are held until it is ready.` on a cold model load.

Proxy already up → unchanged fast path:

```bash
ANTHROPIC_BASE_URL=http://127.0.0.1:8055 bash plugin/scripts/session-start.sh
```

Expected: `pii-hole active · N values masked so far`, returns in under 2 s.

Docker daemon down (run `sudo systemctl stop docker docker.socket` temporarily, and make sure no `piihole` binary is on PATH for this invocation):

```bash
ANTHROPIC_BASE_URL=http://127.0.0.1:8055 PATH=/usr/bin:/bin bash plugin/scripts/session-start.sh
```

Expected: the Docker-daemon WARNING message. Restart the daemon afterwards: `sudo systemctl start docker`.

Base URL not pointing at the proxy → silent:

```bash
ANTHROPIC_BASE_URL= bash plugin/scripts/session-start.sh; echo "exit=$?"
```

Expected: no output, `exit=0`.

- [ ] **Step 4: Commit**

```bash
git add plugin/scripts/session-start.sh plugin/hooks/hooks.json
git commit -m "feat(plugin): auto-start the proxy at session start when configured"
```

---

### Task 3: Docs and `/piihole:start` skill consistency

**Files:**
- Modify: `README.md:22` (docker run example) and the plugin bullet list around `README.md:41-52`
- Modify: `plugin/skills/start/SKILL.md:14-19`
- Modify: `docker-compose.yml` (add `container_name: piihole`)

**Interfaces:**
- Consumes: messages and env vars defined in Tasks 1-2 (`PIIHOLE_AUTOSTART=0`, container name `piihole`).
- Produces: user-facing docs only.

- [ ] **Step 1: Update the README docker run and add the troubleshooting section**

In `README.md`, replace:

```
    docker run -p 127.0.0.1:8055:8055 -v piihole-data:/data ghcr.io/jeremiesamson/pii-hole
```

with:

```
    docker run -d --name piihole --restart unless-stopped \
      -p 127.0.0.1:8055:8055 -v piihole-data:/data ghcr.io/jeremiesamson/pii-hole
```

In the "Claude Code plugin" section, extend the session-start bullet ("A session-start line telling you whether pii-hole is protecting the session.") to:

```
- A session-start line telling you whether pii-hole is protecting the session.
  If `ANTHROPIC_BASE_URL` points at the proxy and it is not running, the hook
  starts it for you (existing Docker container, `piihole serve`, or a fresh
  `docker run`) and waits up to 15 s for it to come up. Set
  `PIIHOLE_AUTOSTART=0` to disable the auto-start.
- While the proxy is configured but unreachable (still loading models, Docker
  daemon down), your prompts are blocked with an explanation instead of
  failing with a connection error, so nothing leaves unprotected.
```

- [ ] **Step 2: Update `/piihole:start` skill launch order**

In `plugin/skills/start/SKILL.md`, replace step 2:

```
2. Detect a launcher and start it in the background:
   - If `command -v piihole` succeeds: `nohup piihole serve >/tmp/piihole.log 2>&1 &`
   - Else if a Docker image is available (`docker image inspect piihole` or `docker image inspect ghcr.io/jeremiesamson/pii-hole` succeeds):
     `docker run -d -p 127.0.0.1:8055:8055 -v piihole-data:/data <image>`
   - Else: tell the user pii-hole is not installed and show both options
     (`pipx install piihole` or `docker run ghcr.io/jeremiesamson/pii-hole`), then stop.
```

with:

```
2. Detect a launcher and start it in the background:
   - If a container named `piihole` exists (`docker ps -a --format '{{.Names}}' | grep -qx piihole`): `docker start piihole`
   - Else if `command -v piihole` succeeds: `nohup piihole serve >/tmp/piihole.log 2>&1 &`
   - Else if a Docker image is available (`docker image inspect piihole` or `docker image inspect ghcr.io/jeremiesamson/pii-hole` succeeds):
     `docker run -d --name piihole --restart unless-stopped -p 127.0.0.1:8055:8055 -v piihole-data:/data <image>`
   - Else: tell the user pii-hole is not installed and show both options
     (`pipx install piihole` or `docker run ghcr.io/jeremiesamson/pii-hole`), then stop.
```

- [ ] **Step 3: Name the compose container**

In `docker-compose.yml`, add `container_name: piihole` under the `piihole:` service (right after the `image:` line), so compose users get the same container name and benefit from the `docker start piihole` auto-start path:

```yaml
services:
  piihole:
    build: .
    image: ghcr.io/jeremiesamson/pii-hole:latest
    container_name: piihole
    ports:
      - "127.0.0.1:8055:8055"
    volumes:
      - piihole-data:/data
    restart: unless-stopped
```

- [ ] **Step 4: Verify the docs**

```bash
grep -n "restart unless-stopped" README.md plugin/skills/start/SKILL.md
grep -n "PIIHOLE_AUTOSTART" README.md
```

Expected: at least one hit per file for the first grep, one hit for the second.

- [ ] **Step 5: Commit**

```bash
git add README.md plugin/skills/start/SKILL.md docker-compose.yml
git commit -m "docs: named container with restart policy, auto-start behaviour"
```

---

### Task 4: End-to-end check through a real Claude Code session

**Files:** none (verification only).

- [ ] **Step 1: Stop the proxy and open a session**

```bash
docker stop piihole 2>/dev/null; pkill -f "piihole serve" 2>/dev/null
ANTHROPIC_BASE_URL=http://127.0.0.1:8055 claude
```

Expected: the session opens with either `pii-hole active …` (auto-start beat the poll) or `pii-hole starting …`; the first prompt either goes through the proxy or is blocked with the pii-hole message. No ECONNREFUSED anywhere.

- [ ] **Step 2: Confirm the proxy ended up running**

```bash
curl -sf http://127.0.0.1:8055/health
```

Expected: `{"status":"ok","detector_ready":true}`.
