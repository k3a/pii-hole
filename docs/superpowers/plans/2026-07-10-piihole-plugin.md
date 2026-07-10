# pii-hole Claude Code Plugin Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build the pii-hole Claude Code plugin: two skills (`/piihole:start`, `/piihole:status`), a DLP guard-rail hook that blocks prompts containing plaintext secrets when the proxy is down, and an ambient session-start status line.

**Architecture:** A plugin under `plugin/` mirroring the green-code layout. Hooks are self-contained bash scripts (curl + jq + grep), with NO dependency on the Python `piihole` package, so the guard-rail works even before the proxy is installed. Skills are Markdown instruction files. A repo-root `.claude-plugin/marketplace.json` publishes the plugin.

**Tech Stack:** Bash, jq, curl, grep -E. Tests are plain bash assertion scripts (no bats); a `python3 -m http.server` stands in for a live proxy in tests.

**Spec:** `docs/superpowers/specs/2026-07-10-piihole-plugin-design.md` (validated 2026-07-10).

## Global Constraints

- Repo root: `/home/jerem/claude-scripts/pii-hole` (git, branch `master`). Plugin lives in `plugin/`.
- Plugin name `piihole`; skills invoked `/piihole:start`, `/piihole:status`. License MIT. Commits in English (Conventional Commits).
- Hooks are self-contained bash (curl + jq + grep), no dependency on the Python `piihole` package.
- Hook fail-open on any tool/environment error (jq or curl absent, proxy unreachable, timeout) → `exit 0`, never block. The hook blocks ONLY on a positively matched secret.
- The DLP hook is silent when the proxy answers `/health`; it only guards when the proxy is down.
- No secret/PII value is ever written to a log or a hook message — only a type label and a 4-char truncated preview.
- Secret patterns (must match the Python detector's SECRET recognizers): `sk-[A-Za-z0-9_-]{16,}`, `gh[pousr]_[A-Za-z0-9]{20,}`, `github_pat_[A-Za-z0-9_]{20,}`, `AKIA[0-9A-Z]{16}`, `eyJ[A-Za-z0-9_-]+\.eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+`, `password[[:space:]]*[=:][[:space:]]*[^[:space:]]+`.
- Health/stats URLs are overridable for tests via `PIIHOLE_HEALTH_URL` / `PIIHOLE_STATS_URL`, else derived from `PIIHOLE_PORT` (default 8055).
- Run tests with `bash tests/plugin/<name>.sh` (exit 0 = pass). Make all scripts executable (`chmod +x`).

---

### Task 1: Plugin scaffolding and marketplace entry

**Files:**
- Create: `plugin/.claude-plugin/plugin.json`
- Create: `.claude-plugin/marketplace.json` (repo root)
- Test: `tests/plugin/test_manifests.sh`

**Interfaces:**
- Consumes: nothing.
- Produces: the plugin manifest (`name: piihole`) and the marketplace descriptor pointing at `./plugin`. Later tasks add `hooks/hooks.json`, `scripts/*.sh`, `skills/*/SKILL.md` inside `plugin/`.

- [ ] **Step 1: Write the failing test**

`tests/plugin/test_manifests.sh`:

```bash
#!/usr/bin/env bash
set -uo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
fail=0
check() { if eval "$2"; then echo "ok - $1"; else echo "FAIL - $1"; fail=1; fi; }

check "plugin.json is valid JSON" "jq -e . '$ROOT/plugin/.claude-plugin/plugin.json' >/dev/null"
check "plugin name is piihole" "[ \"\$(jq -r .name '$ROOT/plugin/.claude-plugin/plugin.json')\" = piihole ]"
check "plugin license is MIT" "[ \"\$(jq -r .license '$ROOT/plugin/.claude-plugin/plugin.json')\" = MIT ]"
check "marketplace.json is valid JSON" "jq -e . '$ROOT/.claude-plugin/marketplace.json' >/dev/null"
check "marketplace references ./plugin" "[ \"\$(jq -r '.plugins[0].source' '$ROOT/.claude-plugin/marketplace.json')\" = ./plugin ]"
check "marketplace plugin name is piihole" "[ \"\$(jq -r '.plugins[0].name' '$ROOT/.claude-plugin/marketplace.json')\" = piihole ]"

exit $fail
```

- [ ] **Step 2: Run test to verify it fails**

Run: `bash tests/plugin/test_manifests.sh`
Expected: FAIL lines (files don't exist / jq errors), exit 1.

- [ ] **Step 3: Create the manifests**

`plugin/.claude-plugin/plugin.json`:

```json
{
  "name": "piihole",
  "version": "0.1.0",
  "description": "A Pi-hole for your AI prompts: DLP guard-rail and controls for the pii-hole anonymizing proxy",
  "author": {
    "name": "Jeremie Samson"
  },
  "repository": "https://github.com/JeremieSamson/pii-hole",
  "license": "MIT",
  "keywords": ["claude-code", "privacy", "pii", "dlp", "anonymization", "security"]
}
```

`.claude-plugin/marketplace.json` (repo root):

```json
{
  "name": "pii-hole-marketplace",
  "description": "Jeremie Samson's pii-hole: a local PII-anonymizing proxy for LLM APIs, with a Claude Code plugin",
  "owner": {
    "name": "Jeremie Samson"
  },
  "plugins": [
    {
      "name": "piihole",
      "source": "./plugin",
      "description": "DLP guard-rail and controls for the pii-hole anonymizing proxy",
      "version": "0.1.0",
      "author": {
        "name": "Jeremie Samson"
      },
      "keywords": ["claude-code", "privacy", "pii", "dlp", "security"],
      "category": "security"
    }
  ]
}
```

- [ ] **Step 4: Run test to verify it passes**

Run: `bash tests/plugin/test_manifests.sh`
Expected: all `ok -` lines, exit 0.

- [ ] **Step 5: Commit**

```bash
git add plugin/.claude-plugin/plugin.json .claude-plugin/marketplace.json tests/plugin/test_manifests.sh
git commit -m "feat(plugin): scaffolding and marketplace entry"
```

---

### Task 2: DLP guard-rail hook

**Files:**
- Create: `plugin/scripts/dlp-guard.sh`
- Test: `tests/plugin/test_dlp_guard.sh`

**Interfaces:**
- Consumes: nothing (self-contained).
- Produces: `plugin/scripts/dlp-guard.sh`, a `UserPromptSubmit` hook. Reads the hook JSON on stdin (`.prompt`), probes the proxy, and emits `{"decision":"block","reason":...}` on a matched secret. Task 4 wires it into `hooks/hooks.json`.

- [ ] **Step 1: Write the failing test**

`tests/plugin/test_dlp_guard.sh`:

```bash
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

run() { # $1=health_url ; stdin=prompt json
  PIIHOLE_HEALTH_URL="$1" "$BASH_BIN" "$GUARD"
}
json() { jq -nc --arg p "$1" '{prompt:$p}'; }

# 1. secret + proxy down -> block, and the full secret is NOT echoed
secret='sk-ant-abcdef0123456789XYZ'
out="$(json "please use $secret now" | run "$DOWN_URL")"
if printf '%s' "$out" | jq -e '.decision=="block"' >/dev/null 2>&1; then pass "blocks secret when proxy down"; else bad "blocks secret when proxy down"; fi
if printf '%s' "$out" | grep -q "$secret"; then bad "reason must not contain the full secret"; else pass "reason omits full secret"; fi

# 2. clean prompt + proxy down -> no output
out="$(json "refactor the parser to v1.2.3" | run "$DOWN_URL")"
if [ -z "$out" ]; then pass "clean prompt passes"; else bad "clean prompt passes"; fi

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
```

- [ ] **Step 2: Run test to verify it fails**

Run: `bash tests/plugin/test_dlp_guard.sh`
Expected: FAIL lines (script missing), exit 1.

- [ ] **Step 3: Write the hook**

`plugin/scripts/dlp-guard.sh`:

```bash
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
```

- [ ] **Step 4: Make executable and run the test**

Run: `chmod +x plugin/scripts/dlp-guard.sh && bash tests/plugin/test_dlp_guard.sh`
Expected: all `ok -` lines, exit 0.

- [ ] **Step 5: Commit**

```bash
git add plugin/scripts/dlp-guard.sh tests/plugin/test_dlp_guard.sh
git commit -m "feat(plugin): DLP guard-rail hook for plaintext secrets"
```

---

### Task 3: Session-start status notice

**Files:**
- Create: `plugin/scripts/session-start.sh`
- Test: `tests/plugin/test_session_start.sh`

**Interfaces:**
- Consumes: nothing.
- Produces: `plugin/scripts/session-start.sh`, a `SessionStart` hook emitting a one-line notice via `hookSpecificOutput.additionalContext` + `systemMessage`. Task 4 wires it into `hooks/hooks.json`.

- [ ] **Step 1: Write the failing test**

`tests/plugin/test_session_start.sh`:

```bash
#!/usr/bin/env bash
set -uo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
SS="$ROOT/plugin/scripts/session-start.sh"
BASH_BIN="$(command -v bash)"
DOWN_URL="http://127.0.0.1:1/health"
DOWN_STATS="http://127.0.0.1:1/api/stats"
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
```

- [ ] **Step 2: Run test to verify it fails**

Run: `bash tests/plugin/test_session_start.sh`
Expected: FAIL lines (script missing), exit 1.

- [ ] **Step 3: Write the hook**

`plugin/scripts/session-start.sh`:

```bash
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
```

- [ ] **Step 4: Make executable and run the test**

Run: `chmod +x plugin/scripts/session-start.sh && bash tests/plugin/test_session_start.sh`
Expected: all `ok -` lines, exit 0.

- [ ] **Step 5: Commit**

```bash
git add plugin/scripts/session-start.sh tests/plugin/test_session_start.sh
git commit -m "feat(plugin): session-start status notice"
```

---

### Task 4: Hooks wiring, skills, and README

**Files:**
- Create: `plugin/hooks/hooks.json`
- Create: `plugin/skills/start/SKILL.md`
- Create: `plugin/skills/status/SKILL.md`
- Modify: `README.md` (add a "Claude Code plugin" section)
- Test: `tests/plugin/test_wiring.sh`

**Interfaces:**
- Consumes: `plugin/scripts/dlp-guard.sh` (Task 2), `plugin/scripts/session-start.sh` (Task 3).
- Produces: the hook registration and the two skills. This completes the plugin.

- [ ] **Step 1: Write the failing test**

`tests/plugin/test_wiring.sh`:

```bash
#!/usr/bin/env bash
set -uo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
P="$ROOT/plugin"
fail=0
check() { if eval "$2"; then echo "ok - $1"; else echo "FAIL - $1"; fail=1; fi; }

check "hooks.json is valid JSON" "jq -e . '$P/hooks/hooks.json' >/dev/null"
check "registers UserPromptSubmit" "jq -e '.hooks.UserPromptSubmit' '$P/hooks/hooks.json' >/dev/null"
check "registers SessionStart" "jq -e '.hooks.SessionStart' '$P/hooks/hooks.json' >/dev/null"
check "UserPromptSubmit points at dlp-guard.sh" "jq -e '.hooks.UserPromptSubmit[0].hooks[0].command | test(\"dlp-guard.sh\")' '$P/hooks/hooks.json' >/dev/null"
check "SessionStart points at session-start.sh" "jq -e '.hooks.SessionStart[0].hooks[0].command | test(\"session-start.sh\")' '$P/hooks/hooks.json' >/dev/null"
check "dlp-guard.sh is executable" "[ -x '$P/scripts/dlp-guard.sh' ]"
check "session-start.sh is executable" "[ -x '$P/scripts/session-start.sh' ]"
check "start skill has name frontmatter" "grep -q '^name: start' '$P/skills/start/SKILL.md'"
check "status skill has name frontmatter" "grep -q '^name: status' '$P/skills/status/SKILL.md'"
check "README documents the plugin" "grep -qi 'piihole:start' '$ROOT/README.md'"

exit $fail
```

- [ ] **Step 2: Run test to verify it fails**

Run: `bash tests/plugin/test_wiring.sh`
Expected: FAIL lines, exit 1.

- [ ] **Step 3: Write hooks.json**

`plugin/hooks/hooks.json`:

```json
{
  "description": "pii-hole: DLP guard-rail and session status",
  "hooks": {
    "UserPromptSubmit": [
      {
        "matcher": "*",
        "hooks": [
          {
            "type": "command",
            "command": "\"${CLAUDE_PLUGIN_ROOT}/scripts/dlp-guard.sh\"",
            "timeout": 5
          }
        ]
      }
    ],
    "SessionStart": [
      {
        "matcher": "startup|clear|compact|resume",
        "hooks": [
          {
            "type": "command",
            "command": "\"${CLAUDE_PLUGIN_ROOT}/scripts/session-start.sh\"",
            "timeout": 10
          }
        ]
      }
    ]
  }
}
```

- [ ] **Step 4: Write the start skill**

`plugin/skills/start/SKILL.md`:

```markdown
---
name: start
description: Start the local pii-hole anonymizing proxy and print the configuration to route Claude through it. Use when the user wants to launch pii-hole, turn on prompt anonymization, or "start the proxy".
---

# pii-hole: start the proxy

Launch the local pii-hole proxy and tell the user how to route traffic through it.

## Steps

1. Probe the proxy: `curl -sf -m 1 http://127.0.0.1:${PIIHOLE_PORT:-8055}/health`.
   If it already answers, tell the user it is already running and skip to step 4.
2. Detect a launcher and start it in the background:
   - If `command -v piihole` succeeds: `nohup piihole serve >/tmp/piihole.log 2>&1 &`
   - Else if a Docker image is available (`docker image inspect piihole` or `docker image inspect ghcr.io/jeremiesamson/pii-hole` succeeds):
     `docker run -d -p 127.0.0.1:8055:8055 -v piihole-data:/data <image>`
   - Else: tell the user pii-hole is not installed and show both options
     (`pipx install piihole` or `docker run ghcr.io/jeremiesamson/pii-hole`), then stop.
3. Poll `http://127.0.0.1:${PIIHOLE_PORT:-8055}/health` until it returns
   `"detector_ready": true` (first start loads spaCy models, allow up to ~90 s).
4. Tell the user to route Claude Code through the proxy by exporting, in their shell:
   `export ANTHROPIC_BASE_URL=http://127.0.0.1:8055`
   Explain that a skill cannot set this in their parent shell, so they must run it themselves.
5. Give the dashboard URL: http://127.0.0.1:8055/dashboard

Never print API keys. If a launch command fails, report the exact error and offer the alternative launcher.
```

- [ ] **Step 5: Write the status skill**

`plugin/skills/status/SKILL.md`:

```markdown
---
name: status
description: Show whether the pii-hole proxy is running and how many values it has masked. Use when the user asks if pii-hole is on, the proxy status, or how much has been anonymized.
---

# pii-hole: status

Report the proxy state and anonymization counters.

## Steps

1. Probe `http://127.0.0.1:${PIIHOLE_PORT:-8055}/health`.
   - If it does not answer: report the proxy is DOWN and suggest `/piihole:start`. Then go to step 4.
   - If it answers: report UP and whether `detector_ready` is true.
2. Fetch `http://127.0.0.1:${PIIHOLE_PORT:-8055}/api/stats` and report:
   total masked (`total_events - failures`), the per-type breakdown (`by_type`),
   and the detection-failure count (`failures`).
3. Check whether `ANTHROPIC_BASE_URL` points at `http://127.0.0.1:8055`.
   If not, warn that Claude Code is not currently routed through the proxy.
4. Give the dashboard URL: http://127.0.0.1:8055/dashboard

Never print API keys or any masked value.
```

- [ ] **Step 6: Add the README section**

Append to `README.md` (English), a section titled `## Claude Code plugin` covering:
- what it adds (`/piihole:start`, `/piihole:status`, the DLP guard-rail, the session notice);
- install: `claude plugin marketplace add JeremieSamson/pii-hole` then `claude plugin install piihole`;
- that the DLP hook only blocks plaintext secrets and only when the proxy is down, and that it does NOT see files Claude later reads (the proxy covers those).

```markdown
## Claude Code plugin

The repo ships a Claude Code plugin that wraps the proxy:

- `/piihole:start` — launch the proxy and print the `ANTHROPIC_BASE_URL` to export.
- `/piihole:status` — show whether the proxy is up and how much it has masked.
- A **DLP guard-rail** hook: if you paste a plaintext secret (API key, token, JWT,
  password) into a prompt **while the proxy is not running**, the prompt is blocked
  with an explanation. When the proxy is up, the hook stays silent — the proxy is
  already anonymizing.
- A session-start line telling you whether pii-hole is protecting the session.

Install:

    claude plugin marketplace add JeremieSamson/pii-hole
    claude plugin install piihole

The guard-rail is a safety net for accidental paste, not a replacement for the proxy:
it matches high-confidence secret patterns only (not names/emails), and it sees only
your prompt text, not files Claude later reads — the proxy is what covers those.
```

- [ ] **Step 7: Run the wiring test and the full plugin suite**

Run:
```bash
chmod +x plugin/scripts/*.sh
for t in tests/plugin/test_manifests.sh tests/plugin/test_dlp_guard.sh tests/plugin/test_session_start.sh tests/plugin/test_wiring.sh; do echo "== $t =="; bash "$t"; done
```
Expected: every test file prints only `ok -` lines and exits 0.

- [ ] **Step 8: Commit**

```bash
git add plugin/hooks/hooks.json plugin/skills README.md tests/plugin/test_wiring.sh
git commit -m "feat(plugin): wire hooks, add start/status skills and README"
```

---

## Out of scope (per spec)

- NER detection (names/emails) in the hook — the proxy's job.
- Persistent plugin config (block/warn toggle) — YAGNI at v1.
- PyPI publishing and the symfolidity article — separate phases.
- Publishing the GitHub repo / pushing — done manually after review, never without confirmation.
