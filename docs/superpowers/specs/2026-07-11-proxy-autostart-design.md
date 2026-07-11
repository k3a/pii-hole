# Proxy auto-start and fail-closed prompt guard

Date: 2026-07-11
Status: approved

## Problem

A user whose shell exports `ANTHROPIC_BASE_URL=http://127.0.0.1:8055` while the
proxy is not running (Docker daemon down, container not restarted after reboot,
`piihole serve` never launched) gets a cryptic ECONNREFUSED from Claude Code on
every API call, with no hint of the cause or the fix.

Two aggravating factors today:

- The `docker run` command in the README and in the `/piihole:start` skill has
  no `--restart` policy and no `--name`, so the container does not survive a
  reboot and cannot be restarted by name.
- The proxy binds its port only after the spaCy models are loaded (the
  `Detector` is built in the FastAPI lifespan before uvicorn starts serving),
  so even a freshly launched proxy refuses connections for a few seconds
  (up to ~90 s on first run).

## Decision

Fail closed with automatic recovery: the plugin tries to start the proxy
itself at session start, and blocks prompts with a clear message while the
proxy is unreachable. No silent fallback to `api.anthropic.com`.

## 1. Auto-start in `plugin/scripts/session-start.sh`

When `/health` does not answer **and** `ANTHROPIC_BASE_URL` points at the
proxy, the hook attempts to start it, in this order:

1. Existing container: `docker start piihole` if `docker ps -a` knows a
   container with that name.
2. Native binary: `nohup piihole serve >/tmp/piihole.log 2>&1 &` if
   `command -v piihole` succeeds.
3. Image present but no container: `docker run -d --name piihole
   --restart unless-stopped -p 127.0.0.1:8055:8055 -v piihole-data:/data
   <image>` (local `piihole` image or `ghcr.io/jeremiesamson/pii-hole`).

Then it polls `/health` for at most 15 s. Outcomes:

- Ready: normal message `pii-hole active · N values masked so far`.
- Started but still loading models: `pii-hole starting, prompts are held
  until it is ready`.
- Launch failed (e.g. Docker daemon down, detected via `docker info`
  failing): explicit warning with the command to run
  (`sudo systemctl start docker`, or `/piihole:start`).

Opt-out: `PIIHOLE_AUTOSTART=0` skips the start attempt and keeps the current
warning behaviour. The hook timeout in `plugin/hooks/hooks.json` is raised
from 10 s to 30 s (docker start/run timeouts plus the 15 s poll).

## 2. Fail-closed guard in `plugin/scripts/dlp-guard.sh`

On `UserPromptSubmit`: if `ANTHROPIC_BASE_URL` points at the proxy and
`/health` does not answer within 1 s, the hook blocks the prompt with an
actionable message (`pii-hole proxy not ready yet, retry in a few seconds or
run /piihole:status`) instead of letting Claude Code hit a dead port. This
replaces the ECONNREFUSED. Cost: one `curl -m 1` per prompt, only when the
variable points at the proxy.

## 3. Docs and skill consistency

- README and `/piihole:start` skill: the `docker run` example gains
  `--name piihole --restart unless-stopped`, which covers reboots (as long as
  the daemon runs) and enables the `docker start` path above.
- README: short "proxy not running?" section explaining the auto-start
  behaviour and the `PIIHOLE_AUTOSTART=0` opt-out.

## Out of scope

- No fail-open fallback to `api.anthropic.com` (silent PII leak, contrary to
  the tool's promise).
- No bundled systemd service (the Docker restart policy covers the need).
- No attempt to start the Docker daemon itself (requires sudo).

## Testing

The Python suite is unaffected; the hooks are bash. Manual verification of the
three scenarios: proxy up, proxy down with Docker daemon up (container
existing / image only / native binary), Docker daemon down. Plus one real
Claude Code launch through the hooks to confirm the messages and the prompt
block.
