# pii-hole

A Pi-hole for your AI prompts. Local proxy that strips PII and secrets from
your LLM API requests before they leave your machine, and puts them back in
the responses. Anthropic Messages API first.

## Quick start

    make install models
    piihole serve
    ANTHROPIC_BASE_URL=http://127.0.0.1:8055 claude

Dashboard: http://127.0.0.1:8055/dashboard
