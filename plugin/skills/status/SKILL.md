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
