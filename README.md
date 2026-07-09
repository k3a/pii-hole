# pii-hole

A Pi-hole for your AI prompts. Local proxy that strips PII and secrets from
your LLM API requests before they leave your machine, and puts them back in
the responses. Anthropic Messages API first.

## Quick start

    make install models
    piihole serve
    ANTHROPIC_BASE_URL=http://127.0.0.1:8055 claude

Dashboard: http://127.0.0.1:8055/dashboard

## Docker

Always bind the published port to loopback. The image listens on `0.0.0.0`
inside the container, and the dashboard and audit API (`/api/events`) expose
the real detected values. Publishing the port on all interfaces would hand
them to your whole network:

    docker run -p 127.0.0.1:8055:8055 -v piihole-data:/data ghcr.io/jeremiesamson/pii-hole

The bundled `docker-compose.yml` already uses `127.0.0.1:8055:8055`.

## Security caveats

- **The audit database contains real PII and secrets.** Every masked value is
  stored in clear in the SQLite file (`/data/piihole.db` in Docker, `./piihole.db`
  otherwise) so you can review what was sent. The file is created `chmod 600`;
  keep the `/data` volume private, exclude it from backups you share, and wipe
  it when you no longer need the trail.
- **pii-hole reduces exposure, it does not guarantee zero leakage.** Detection
  relies on NER models and regex patterns; false negatives happen, especially
  on unusual names, formats, or languages other than French and English. Treat
  it as a safety net, not as a compliance boundary.
