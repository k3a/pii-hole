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
   - If a container named `piihole` exists (`docker ps -a --format '{{.Names}}' | grep -qx piihole`): `docker start piihole`
   - Else if `command -v piihole` succeeds: `nohup piihole serve >/tmp/piihole.log 2>&1 &`
   - Else if a Docker image is available (`docker image inspect piihole` or `docker image inspect ghcr.io/jeremiesamson/pii-hole` succeeds):
     `docker run -d --name piihole --restart unless-stopped -p 127.0.0.1:8055:8055 -v piihole-data:/data <image>`
   - Else: tell the user pii-hole is not installed and show both options
     (`pipx install piihole` or `docker run ghcr.io/jeremiesamson/pii-hole`), then stop.
3. Poll `http://127.0.0.1:${PIIHOLE_PORT:-8055}/health` until it returns
   `"detector_ready": true` (first start loads spaCy models, allow up to ~90 s).
4. Tell the user to route Claude Code through the proxy by exporting, in their shell:
   `export ANTHROPIC_BASE_URL=http://127.0.0.1:8055`
   Explain that a skill cannot set this in their parent shell, so they must run it themselves.
5. Give the dashboard URL: http://127.0.0.1:8055/dashboard

Never print API keys. If a launch command fails, report the exact error and offer the alternative launcher.
