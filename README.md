# pii-hole

A Pi-hole for your AI prompts. Local proxy that strips PII and secrets from
your LLM API requests before they leave your machine, and puts them back in
the responses. Supports the Anthropic Messages API and the OpenAI Responses API
(Codex CLI) and Chat Completions.

![pii-hole replacing a name, an email, an API key and an IP address on the way
out, and restoring them in the reply](docs/demo/demo.gif)

The recording is real: the middle line is printed by the upstream from the
request body it actually received. Reproduce it with `docs/demo/run.sh`.

## Quick start

    pip install .
    piihole serve
    ANTHROPIC_BASE_URL=http://127.0.0.1:8055 claude

Dashboard: http://127.0.0.1:8055/dashboard

## Codex CLI (OpenAI Responses API)

`/v1/responses` is anonymized and restored (streaming included) against
`PIIHOLE_OPENAI_UPSTREAM` (default `https://api.openai.com`). In
`~/.codex/config.toml`:

    openai_base_url = "http://127.0.0.1:8055/v1"

Codex with a ChatGPT login talks to `https://chatgpt.com/backend-api/codex`
instead: set `PIIHOLE_OPENAI_UPSTREAM=https://chatgpt.com/backend-api/codex`
and point Codex at `http://127.0.0.1:8055` (the proxy also serves `/responses`).
Compressed request bodies are refused with a 415 rather than forwarded
uninspected; WebSocket transport is not proxied.
`/v1/chat/completions` is anonymized the same way.

## Docker

Always bind the published port to loopback. The image listens on `0.0.0.0`
inside the container, and the dashboard and audit API (`/api/events`) expose
the real detected values. Publishing the port on all interfaces would hand
them to your whole network:

    docker run -d --name piihole --restart unless-stopped \
      -p 127.0.0.1:8055:8055 -v piihole-data:/data ghcr.io/k3a/piihole:latest

The bundled `docker-compose.yml` already uses `127.0.0.1:8055:8055`.

## Built-in detectors

Six detectors run by default. Each produces one entity type, which is also
its name in the dashboard and in banlist file names:

| Name | Detects | Token |
|---|---|---|
| `EMAIL_ADDRESS` | email addresses | `[EMAIL_n]` |
| `PHONE_NUMBER` | phone numbers (Presidio `PhoneRecognizer`) | `[PHONE_n]` |
| `CREDIT_CARD` | card numbers (checksum-validated) | `[CARD_n]` |
| `IP_ADDRESS` | IPv4 and IPv6 addresses | `[IP_n]` |
| `IBAN_CODE` | IBANs (checksum-validated) | `[IBAN_n]` |
| `SECRET` | vendor-prefixed keys (`sk-...`, `ghp_...`/`github_pat_...`, `AKIA...`), JWTs, `password=...` | `[SECRET_n]` |

`PERSON` is not a built-in detector: names are only masked through the
[banlist](#banlist). `PIIHOLE_KEYVALUE` ([below](#keyvalue-secrets-opt-in)) is
a separate opt-in detector.

To turn detectors off, set `PIIHOLE_DISABLED_DETECTORS` to a comma-separated
list of the names above (case-insensitive):

    PIIHOLE_DISABLED_DETECTORS=PHONE_NUMBER,IP_ADDRESS

- Everything is enabled by default.
- An unknown name stops the proxy at startup, so a typo cannot silently leave
  a detector running.
- Disabling a detector does not affect banlist files of the same type: an
  `IP_ADDRESS.txt` banlist still masks what it matches.
- Disabling `SECRET` also drops the `password=...` pattern (it is part of
  that detector), but not the opt-in key/value detector.

## Allowlist

pii-hole ships a built-in allowlist of technical terms that detectors
commonly mistake for personal data (Docker, Token, Skill, ...). You can
extend it with your own file, Pi-hole style:

```
# ~/.config/piihole/allowlist.txt — one term per line
Hugo
Claude
```

- Matching is exact and case-insensitive on the detected value. A detected
  span wider than the term (a banlist regex that also grabs the words around
  it) will not match, so the allowlist helps most on terms detected on their
  own.
- Applies to every entity type except SECRET: API keys and passwords are
  never allowlistable, even if listed.
- The built-in list deliberately excludes terms that collide with real
  first names (Hugo, Claude). Add them yourself if you accept the
  trade-off.
- Override the file location with `PIIHOLE_ALLOWLIST`.
- In Docker, `~/.config/piihole` is bind-mounted read-only by the bundled
  compose file, so the same path works inside the container. Create the
  directory before the first `docker compose up`: without the mount the
  container only ever sees the built-in list.
- The list is loaded at startup: restart the proxy after editing.

## Banlist

Names are **not** detected automatically: NER-based person detection flagged
too much ordinary text, so it was removed. To mask people (or anything else
the built-in detectors miss), list regexes in a banlist directory next to the
allowlist, one file per entity type:

```
~/.config/piihole/banlist/
├── PERSON.txt        # built-in type, empty by default
├── IP_ADDRESS.txt    # added on top of the built-in detector
└── CUSTOMER_ID.txt   # a type you invent
```

```
# ~/.config/piihole/banlist/PERSON.txt — one regex per line
marie\s+dubois
\bjean-luc\b
```

- Files are named `<TYPE>.txt`. Built-in types are `PERSON` and the
  [built-in detectors](#built-in-detectors) above; any
  other name (letters, digits, `_`, up to 32 chars) defines a new type whose
  token is `[CUSTOMER_ID_1]` and which appears under that name in the dashboard.
- Each line is a regular expression (Python `regex` syntax), always
  **case-insensitive**. Plain keywords work too, since a keyword is a regex;
  escape regex metacharacters (`\.`, `\(`) when you mean them literally.
  Use `\b` for whole-word matches, otherwise `ann` also matches inside "Joanna".
- Blank lines and lines starting with `#` are skipped. `#` elsewhere is part
  of the regex, and surrounding whitespace on a line is trimmed (use `\s` or
  `[ ]` for significant spaces).
- A regex that is invalid or can match the empty string stops the proxy at
  startup with the file and line, rather than being silently ignored.
- Matches are added to the built-in detectors. The allowlist still wins over
  them, except for `SECRET`.
- All banlist regexes share the `PIIHOLE_DETECTION_TIMEOUT` budget. A runaway
  pattern (catastrophic backtracking) aborts detection instead of spinning, so
  the request is rejected in strict mode and otherwise forwarded unmasked with
  `X-Piihole-Bypassed: true`. Keep patterns simple.
- `examples/banlist/` has ready-made files adapted from
  [gitleaks](https://github.com/gitleaks/gitleaks) (MIT): `SECRET.txt` with ~60
  vendor token formats (Slack, GitLab, Stripe, npm, SendGrid, ...) and
  `PRIVATE_KEY.txt` for PEM blocks. `HASH.txt` masks crypt/`/etc/shadow` password
  hashes (`$6$…`, `$y$…`, `$2b$…`, argon2; at least 10 characters after the
  `$id$` prefix, raw hex digests are not matched). Copy the ones you want into your banlist
  directory.
- The dashboard's **Rule** column (and `rule` in `/api/events`) says what matched: `<file name>:<line>` for a banlist entry, or the built-in pattern name (`api-key-sk`, `IPv4`, `Email (Medium)`, ...).
- Override the directory with `PIIHOLE_BANLIST`. It is loaded at startup:
  restart the proxy after editing. In Docker it lives under the same
  read-only `~/.config/piihole` mount as the allowlist.

## Key/value secrets (opt-in)

Set `PIIHOLE_KEYVALUE=1` to also mask secrets written as `key = value` in
config-like text: YAML, JSON, XML (elements and `<add key=".." value=".."/>`),
TOML, ini, `.env`, shell, CLI flags and source code. Only the **value** is
replaced by a `[SECRET_n]` token, so the key (`db_password:`) stays readable.

- A key is sensitive when its name *ends* in `password`, `passwd`, `passphrase`,
  `pwd`, `secret`, `secret_key`, `token`, `api_key`, `access_key`, `private_key`
  or `credential(s)` (`DB_PASSWORD`, `githubToken`). `max_tokens`,
  `tokenizer` and `password_file` are left alone.
- Placeholders are skipped by default: `${VAR}`, `$VAR`, `{{ x }}`, `<your-key>`,
  `changeme`, `null`, `true`, `****`, `xxxx`, `your_api_key`, calls such as
  `os.getenv(...)`. Set `PIIHOLE_KEYVALUE_PLACEHOLDERS=1` to mask them too.
  Empty values and tokens pii-hole already issued are never masked.
- `PIIHOLE_KEYVALUE_MIN_LENGTH` (default `0`) and `PIIHOLE_KEYVALUE_MIN_ENTROPY`
  (Shannon bits per character, default `0`) skip short or low-entropy values.
  With both at `0` everything except placeholders is masked.
- Vendor patterns (`sk-...`, `ghp_...`) win on overlap and keep their rule name;
  otherwise the rule shows as `kv-assignment`, `kv-typed-assignment`,
  `kv-xml-element` or `kv-xml-attribute`.
- When enabled it replaces the built-in `password-assignment` pattern, which
  masked the whole `password: value` text and ignored the placeholder options.
- Expect false positives on prose such as "the password is stored" (it masks
  `is`), which is why it is off by default.

## Security caveats

- **The audit database never stores full values.** Detected values are masked
  before they are written and everything shown (dashboard, `/api/events`) is
  masked too: at most a fifth of the value is kept, as up to 5 leading and up to 2
  trailing characters around `***` (`sk-ab***x7`, `j***n`). Short values are
  almost entirely hidden. The real values live in the proxy's memory only, for as long as it
  runs, so restarting it forgets every mapping (clients re-send the whole
  conversation, so nothing is lost). Databases written by earlier versions are
  scrubbed once on startup: old values are masked, the old `mappings` table is
  dropped and the file is compacted. Still keep the `/data` volume private: the
  masked prefixes, tokens and timestamps are a trail of what you sent.
- **pii-hole reduces exposure, it does not guarantee zero leakage.** Detection
  relies on regex patterns and checksums (no NER): names are only masked if you
  list them in the banlist, and unusual formats can be missed. Treat it as a
  safety net, not as a compliance boundary.

## Claude Code plugin

The repo ships a Claude Code plugin that wraps the proxy:

- `/piihole:start` — launch the proxy and print the `ANTHROPIC_BASE_URL` to export.
- `/piihole:status` — show whether the proxy is up and how much it has masked.
- `/piihole:log` — show the recent values that were redacted from your prompts
  (PII shown in full, secrets truncated so they are not re-exposed).
- A **DLP guard-rail** hook: if you paste a plaintext secret (API key, token, JWT,
  password) into a prompt **while the proxy is not running**, the prompt is blocked
  with an explanation. When the proxy is up, the hook stays silent — the proxy is
  already anonymizing.
- A session-start line telling you whether pii-hole is protecting the session.
  If `ANTHROPIC_BASE_URL` points at the proxy and it is not running, the hook
  starts it for you (existing Docker container, `piihole serve`, or a fresh
  `docker run`) and waits up to 15 s for it to come up. Set
  `PIIHOLE_AUTOSTART=0` to disable the auto-start.
- While the proxy is configured but unreachable (still starting, Docker
  daemon down), your prompts are blocked with an explanation instead of
  failing with a connection error, so nothing leaves unprotected.

Install:

    claude plugin marketplace add JeremieSamson/pii-hole
    claude plugin install piihole

The guard-rail is a safety net for accidental paste, not a replacement for the proxy:
it matches high-confidence secret patterns only (not names/emails), and it sees only
your prompt text, not files Claude later reads — the proxy is what covers those.
