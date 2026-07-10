---
name: log
description: Show the recent values pii-hole has redacted from your prompts (the anonymization query log). Use when the user asks what was censored, masked, redacted, or removed, or wants to see the pii-hole audit trail.
---

# pii-hole: redaction log

Show what the proxy has masked, reading its audit trail.

## Steps

1. Probe `http://127.0.0.1:${PIIHOLE_PORT:-8055}/health`.
   - If it does not answer: tell the user the proxy is DOWN, so the live log is
     unavailable; the full trail still lives in the audit database
     (`/data/piihole.db` in Docker, `./piihole.db` otherwise) and in the
     dashboard at http://127.0.0.1:8055/dashboard. Then stop.
2. Fetch the recent events: `curl -s "http://127.0.0.1:${PIIHOLE_PORT:-8055}/api/events?limit=20"`.
   It returns a JSON array, newest first, each item with:
   `ts`, `entity_type`, `value`, `token`, `lang`, `direction`.
3. Render a compact table with columns: Time (the `ts`, trimmed to `YYYY-MM-DD HH:MM:SS`),
   Type (`entity_type`), Value, Token, Dir (`direction`: `request` = masked on the
   way out, `response` = restored on the way back).
   - **Show the full `value` for PII types** (PERSON, EMAIL_ADDRESS, PHONE_NUMBER,
     IP_ADDRESS, IBAN_CODE, CREDIT_CARD) — that is the point, so the user sees
     exactly what was removed.
   - **Truncate `value` for `entity_type == "SECRET"`** to the first 4 characters
     followed by `…`, so API keys / tokens / passwords are not re-exposed in clear
     in this conversation.
   - Rows with `entity_type == "DETECTION_FAILURE"` are bypass events: show them as
     `DETECTION_FAILURE` with the reason in place of a value, no token.
4. If the array is empty, tell the user nothing has been redacted yet.
5. End with the dashboard URL for the full history: http://127.0.0.1:8055/dashboard

Never print a full SECRET value. Never print API keys from the environment.
