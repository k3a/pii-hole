# pii-hole — Allowlist and syntax filter for false positives

Date: 2026-07-10
Status: approved

## Problem

The detector runs Presidio + spaCy NER (fr + en) on every text. On mixed
FR/EN technical prose full of markdown, the PERSON entity produces heavy
false positives: technical terms (Docker, Token, Skill), markdown fragments
(`| If`, `<EXTREMELY_IMPORTANT`), code snippets. Presidio assigns a flat
score (~0.85) to every spaCy entity, so no threshold can separate real
names from noise. The noise degrades prompt readability for the upstream
model and pollutes the audit log.

## Decisions (validated with user)

1. **Privacy first (recall)**: only filter cases that are 100% certain not
   to be PII. Aggressive masking stays the default. No case heuristics, no
   context requirement, dual-language detection kept.
2. **Allowlist = built-in list + user file**, Pi-hole style.
3. **Allowlist applies to all entity types except SECRET.** SECRET values
   are never allowlistable.

## Design

### New module `src/piihole/allowlist.py`

- `BUILTIN_TERMS`: technical terms that are unambiguously not human names
  (Docker, Kubernetes, Token, Skill, Anthropic, Claude, GitHub, Symfony,
  Presidio, Bash, Markdown, ...). Terms that collide with real first names
  (Hugo, Léon, ...) are deliberately excluded from the built-in list; users
  add them to their own file if they accept the trade-off.
- `load_allowlist(path: str) -> frozenset[str]`: merges `BUILTIN_TERMS`
  with the user file. File format: one term per line, blank lines and `#`
  comments ignored. All terms normalized with `casefold()`. Missing file =
  built-in list only, no error.

### Config (`src/piihole/config.py`)

- New setting `allowlist_path: str = "~/.config/piihole/allowlist.txt"`,
  overridable via `PIIHOLE_ALLOWLIST`.
- Loaded once at proxy startup; changes require a restart (documented).

### Post-filter in `Detector._detect()`

Applied after `_merge_overlaps`, before caching:

1. **Allowlist rule**: drop the span when
   `text[span.start:span.end].strip().casefold()` is in the allowlist and
   `entity_type != "SECRET"`.
2. **Impossible-name syntax rule** (PERSON spans only): drop the span when
   the value contains any character of `` | ` < > = { } [ ] ( ) # * _ @ / \ + ``,
   any digit, or a newline. No real personal name contains these.

Everything else is unchanged: dual-language analysis, overlap merge,
token vault, streaming restore.

### Cache

The filter runs before `_span_cache` insertion, so repeated texts cost
nothing extra. Dropped spans produce no audit event and no token. Auditing
"non-maskings" is explicitly out of scope for this iteration.

## Tests

- `tests/test_allowlist.py`: file loading (missing, empty, comments,
  mixed case), builtin + user merge.
- `tests/test_detector.py` additions:
  - "Docker" / "Token" no longer masked;
  - a real name (e.g. "Jean Dupont") still masked;
  - a secret (`sk-...`) added to the user allowlist is still masked;
  - PERSON spans containing markdown/code characters dropped
    (`| If`, `<EXTREMELY_IMPORTANT`, values with digits);
  - user file term (e.g. "Hugo") honored when present.

## Docs

README: new "Allowlist" section — file location and format, restart
required, SECRET exception. Dashboard unchanged.

## Out of scope

- Audit/dashboard visibility of dropped spans.
- Hot reload of the allowlist.
- Per-entity allowlists or regex allowlist entries.
- Language detection to run a single NER model per text.
