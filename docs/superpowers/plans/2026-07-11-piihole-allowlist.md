# pii-hole Allowlist + Syntax Filter Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Eliminate PERSON false positives (technical terms, markdown fragments) via a built-in + user allowlist and an impossible-name syntax filter, without weakening real PII masking.

**Architecture:** A new `allowlist.py` module loads a built-in term set merged with an optional user file. A pure function `keep_span()` in `detector.py` drops allowlisted spans (all entities except SECRET) and PERSON spans containing characters impossible in a real name. The filter runs in `Detector._detect()` after `_merge_overlaps`, before the span cache.

**Tech Stack:** Python 3.11+, Presidio + spaCy (unchanged), pytest.

**Spec:** `docs/superpowers/specs/2026-07-10-piihole-allowlist-design.md`

## Global Constraints

- Privacy first: only 100%-certain cases are filtered. No case heuristics, no context requirement, dual-language detection kept.
- SECRET spans are never allowlistable.
- Built-in list contains only terms that are unambiguously not human first names (no "Hugo", no bare "Claude"; "Claude Code" as a bigram is fine).
- Allowlist matching: exact match on `value.strip().casefold()`.
- Allowlist loaded once at startup; changes require restart.
- No code comments, no docblocks (project convention).
- All commands run from `/home/jerem/claude-scripts/pii-hole`. Test runner: `python -m pytest`.

---

### Task 1: Allowlist module

**Files:**
- Create: `src/piihole/allowlist.py`
- Test: `tests/test_allowlist.py`

**Interfaces:**
- Depends on: nothing.
- Produces: `BUILTIN_TERMS: frozenset[str]` (casefolded) and `load_allowlist(path: str) -> frozenset[str]`, imported by Task 4.

- [ ] **Step 1: Write the failing tests**

Create `tests/test_allowlist.py`:

```python
from piihole.allowlist import BUILTIN_TERMS, load_allowlist


def test_missing_file_returns_builtin_terms(tmp_path):
    terms = load_allowlist(str(tmp_path / "absent.txt"))
    assert terms == BUILTIN_TERMS


def test_user_file_merges_with_builtin(tmp_path):
    f = tmp_path / "allowlist.txt"
    f.write_text("Hugo\n\n# commentaire\n  Mon Terme  \n", encoding="utf-8")
    terms = load_allowlist(str(f))
    assert "hugo" in terms
    assert "mon terme" in terms
    assert BUILTIN_TERMS <= terms


def test_inline_comments_are_stripped(tmp_path):
    f = tmp_path / "allowlist.txt"
    f.write_text("Claude  # prénom assumé\n", encoding="utf-8")
    assert "claude" in load_allowlist(str(f))


def test_terms_are_casefolded(tmp_path):
    f = tmp_path / "allowlist.txt"
    f.write_text("HUGO\n", encoding="utf-8")
    assert "hugo" in load_allowlist(str(f))


def test_builtin_terms_are_casefolded():
    assert all(t == t.casefold() for t in BUILTIN_TERMS)


def test_builtin_contains_known_tech_terms():
    assert {"docker", "token", "skill", "claude code"} <= BUILTIN_TERMS


def test_builtin_excludes_first_name_collisions():
    assert "hugo" not in BUILTIN_TERMS
    assert "claude" not in BUILTIN_TERMS
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python -m pytest tests/test_allowlist.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'piihole.allowlist'`

- [ ] **Step 3: Write the implementation**

Create `src/piihole/allowlist.py`:

```python
from __future__ import annotations

from pathlib import Path

BUILTIN_TERMS = frozenset(
    term.casefold()
    for term in (
        "Anthropic",
        "Apache",
        "Bash",
        "Claude Code",
        "Cloudflare",
        "Debian",
        "Docker",
        "Dockerfile",
        "GitHub",
        "GitLab",
        "Grafana",
        "JavaScript",
        "Kubernetes",
        "Linux",
        "Makefile",
        "Markdown",
        "MySQL",
        "Nginx",
        "PostgreSQL",
        "Presidio",
        "Prometheus",
        "PyPI",
        "Python",
        "RabbitMQ",
        "Raspberry Pi",
        "Redis",
        "Skill",
        "spaCy",
        "SQLite",
        "Symfony",
        "Tailscale",
        "Token",
        "TypeScript",
        "Ubuntu",
        "Umami",
        "WordPress",
    )
)


def load_allowlist(path: str) -> frozenset[str]:
    file = Path(path).expanduser()
    if not file.is_file():
        return BUILTIN_TERMS
    terms = set(BUILTIN_TERMS)
    for line in file.read_text(encoding="utf-8").splitlines():
        term = line.split("#", 1)[0].strip()
        if term:
            terms.add(term.casefold())
    return frozenset(terms)
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python -m pytest tests/test_allowlist.py -v`
Expected: 7 PASS

- [ ] **Step 5: Commit**

```bash
git add src/piihole/allowlist.py tests/test_allowlist.py
git commit -m "feat(allowlist): builtin technical terms plus user file loader"
```

---

### Task 2: Config setting `allowlist_path`

**Files:**
- Modify: `src/piihole/config.py`
- Test: `tests/test_config.py`

**Interfaces:**
- Depends on: nothing.
- Produces: `Settings.allowlist_path: str` (default `"~/.config/piihole/allowlist.txt"`), env override `PIIHOLE_ALLOWLIST`. Used by Task 4.

- [ ] **Step 1: Write the failing tests**

In `tests/test_config.py`, add to `test_defaults` after the `detection_timeout` assertion:

```python
    assert s.allowlist_path == "~/.config/piihole/allowlist.txt"
```

Add at the end of the file:

```python
def test_allowlist_path_from_env(monkeypatch):
    monkeypatch.setenv("PIIHOLE_ALLOWLIST", "/tmp/custom-allowlist.txt")
    assert Settings.from_env().allowlist_path == "/tmp/custom-allowlist.txt"
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python -m pytest tests/test_config.py -v`
Expected: `test_defaults` and `test_allowlist_path_from_env` FAIL with `AttributeError: 'Settings' object has no attribute 'allowlist_path'`

- [ ] **Step 3: Write the implementation**

In `src/piihole/config.py`, add a field to `Settings` after `detection_timeout`:

```python
    allowlist_path: str = "~/.config/piihole/allowlist.txt"
```

In `from_env`, add after the `detection_timeout=...` argument:

```python
            allowlist_path=os.getenv("PIIHOLE_ALLOWLIST", cls.allowlist_path),
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python -m pytest tests/test_config.py -v`
Expected: all PASS

- [ ] **Step 5: Commit**

```bash
git add src/piihole/config.py tests/test_config.py
git commit -m "feat(config): allowlist_path setting with PIIHOLE_ALLOWLIST override"
```

---

### Task 3: Pure filter function `keep_span`

**Files:**
- Modify: `src/piihole/detector.py`
- Test: `tests/test_detector.py`

**Interfaces:**
- Depends on: nothing (pure function, no Presidio needed).
- Produces: `keep_span(entity_type: str, value: str, allowlist: frozenset[str]) -> bool` in `piihole.detector`, used by Task 4.

- [ ] **Step 1: Write the failing tests**

In `tests/test_detector.py`, change the imports to:

```python
from presidio_analyzer import RecognizerResult

from piihole.detector import Detector, keep_span
from piihole.mapping import TokenVault
```

Add at the end of the file:

```python
def test_keep_span_drops_allowlisted_value():
    assert keep_span("PERSON", "Docker", frozenset({"docker"})) is False


def test_keep_span_strips_and_casefolds():
    assert keep_span("IP_ADDRESS", " DOCKER ", frozenset({"docker"})) is False


def test_keep_span_never_allowlists_secret():
    assert keep_span("SECRET", "Docker", frozenset({"docker"})) is True


def test_keep_span_drops_person_with_impossible_syntax():
    for value in (
        "| If",
        "<EXTREMELY_IMPORTANT",
        "Truncate `value` for `entity_type =",
        "Jean2",
        "ligne\nsuivante",
        "chemin/vers",
        "EXTREMELY_IMPORTANT",
    ):
        assert keep_span("PERSON", value, frozenset()) is False


def test_keep_span_keeps_real_names():
    assert keep_span("PERSON", "Jean Dupont", frozenset({"docker"})) is True
    assert keep_span("PERSON", "Marie-Claire d'Aubigné", frozenset()) is True


def test_keep_span_syntax_rule_is_person_only():
    assert keep_span("EMAIL_ADDRESS", "jean@exemple.fr", frozenset()) is True
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python -m pytest tests/test_detector.py -k keep_span -v`
Expected: collection error `ImportError: cannot import name 'keep_span'`

- [ ] **Step 3: Write the implementation**

In `src/piihole/detector.py`, add `import re` at the top (after `from __future__ import annotations` and the blank line, before the dataclasses import), then add after `SECRET_PATTERNS`:

```python
IMPOSSIBLE_NAME_RE = re.compile(r"[|`<>={}()\[\]#*_@/\\+\n\d]")


def keep_span(entity_type: str, value: str, allowlist: frozenset[str]) -> bool:
    if entity_type != "SECRET" and value.strip().casefold() in allowlist:
        return False
    if entity_type == "PERSON" and IMPOSSIBLE_NAME_RE.search(value):
        return False
    return True
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python -m pytest tests/test_detector.py -k keep_span -v`
Expected: 6 PASS

- [ ] **Step 5: Commit**

```bash
git add src/piihole/detector.py tests/test_detector.py
git commit -m "feat(detector): keep_span filter for allowlist and impossible-name syntax"
```

---

### Task 4: Wire the filter into `Detector`

**Files:**
- Modify: `src/piihole/detector.py`
- Modify: `tests/conftest.py`
- Test: `tests/test_detector.py`

**Interfaces:**
- Depends on: `load_allowlist` (Task 1), `Settings.allowlist_path` (Task 2), `keep_span` (Task 3).
- Produces: `Detector` instances expose `_allowlist: frozenset[str]`; `_detect` drops filtered spans before caching.

- [ ] **Step 1: Make the test fixture hermetic**

In `tests/conftest.py`, change the imports and the `detector` fixture so a developer's real `~/.config/piihole/allowlist.txt` cannot influence tests:

```python
from dataclasses import replace

import pytest

from piihole.config import Settings
from piihole.detector import Detection, Detector
from piihole.mapping import TokenVault


@pytest.fixture(scope="session")
def detector() -> Detector:
    settings = replace(
        Settings.from_env(), allowlist_path="/nonexistent/piihole-allowlist.txt"
    )
    return Detector(settings)
```

(`FakeDetector`, `ExplodingDetector` and `app_settings` stay unchanged.)

- [ ] **Step 2: Write the failing integration tests**

Add at the end of `tests/test_detector.py`:

```python
def test_builtin_allowlist_spares_technical_terms(detector):
    vault = TokenVault()
    out, _ = detector.anonymize("Utilise Docker pour le déploiement.", vault)
    assert "Docker" in out
    out, _ = detector.anonymize("Invoke the Skill tool before anything else.", vault)
    assert "Skill" in out


def test_real_name_still_masked(detector):
    vault = TokenVault()
    out, detections = detector.anonymize("Rendez-vous avec Jean Dupont demain.", vault)
    assert "Jean Dupont" not in out
    assert any(d.entity_type == "PERSON" for d in detections)


def test_person_span_with_markdown_syntax_not_masked(detector):
    vault = TokenVault()
    text = "| If a skill applies | Use it |"
    out, detections = detector.anonymize(text, vault)
    assert out == text
    assert detections == []


def test_user_allowlist_term_is_honored(detector, monkeypatch):
    monkeypatch.setattr(detector, "_allowlist", detector._allowlist | {"marie dubois"})
    vault = TokenVault()
    out, _ = detector.anonymize("Appelle Marie Dubois ce soir.", vault)
    assert "Marie Dubois" in out


def test_secret_stays_masked_even_when_allowlisted(detector, monkeypatch):
    key = "sk-abcdefghijklmnop123456"
    monkeypatch.setattr(detector, "_allowlist", detector._allowlist | {key.casefold()})
    vault = TokenVault()
    out, detections = detector.anonymize(f"api key: {key}", vault)
    assert key not in out
    assert any(d.entity_type == "SECRET" for d in detections)
```

- [ ] **Step 3: Run tests to verify they fail**

Run: `python -m pytest tests/test_detector.py -v`
Expected: the five new tests FAIL (`AttributeError: 'Detector' object has no attribute '_allowlist'` for the monkeypatch ones; masked technical terms for the others). The pre-existing tests must still PASS.

- [ ] **Step 4: Write the implementation**

In `src/piihole/detector.py`:

Add to the imports:

```python
from .allowlist import load_allowlist
```

In `Detector.__init__`, add before `self._span_cache = {}`:

```python
        self._allowlist = load_allowlist(settings.allowlist_path)
```

Replace the `return self._merge_overlaps(candidates)` line at the end of `_detect` with:

```python
        return [
            (span, lang)
            for span, lang in self._merge_overlaps(candidates)
            if keep_span(span.entity_type, text[span.start : span.end], self._allowlist)
        ]
```

- [ ] **Step 5: Run the full detector test file**

Run: `python -m pytest tests/test_detector.py tests/test_allowlist.py -v`
Expected: all PASS

- [ ] **Step 6: Run the whole suite**

Run: `python -m pytest`
Expected: all PASS (proxy/stream/audit tests use `FakeDetector` and are unaffected)

- [ ] **Step 7: Commit**

```bash
git add src/piihole/detector.py tests/conftest.py tests/test_detector.py
git commit -m "feat(detector): drop allowlisted and impossible-name spans before caching"
```

---

### Task 5: README documentation

**Files:**
- Modify: `README.md`

**Interfaces:**
- Depends on: behavior implemented in Tasks 1-4.
- Produces: user-facing docs only.

- [ ] **Step 1: Add the Allowlist section**

In `README.md`, insert after the `## Docker` section and before `## Security caveats`:

````markdown
## Allowlist

pii-hole ships a built-in allowlist of technical terms that NER models
commonly mistake for person names (Docker, Token, Skill, ...). You can
extend it with your own file, Pi-hole style:

```
# ~/.config/piihole/allowlist.txt — one term per line
Hugo
Claude
```

- Matching is exact and case-insensitive on the detected value.
- Applies to every entity type except SECRET: API keys and passwords are
  never allowlistable, even if listed.
- The built-in list deliberately excludes terms that collide with real
  first names (Hugo, Claude). Add them yourself if you accept the
  trade-off.
- Override the file location with `PIIHOLE_ALLOWLIST`. In Docker, mount
  the file and point the variable at it.
- The list is loaded at startup: restart the proxy after editing.

PERSON spans containing characters impossible in a real name
(`` | ` < > = { } [ ] ( ) # * _ @ / \ + ``, digits, newlines) are also
dropped, which removes most markdown/code false positives.
````

- [ ] **Step 2: Verify the README renders**

Run: `grep -n "## Allowlist" README.md && grep -n "PIIHOLE_ALLOWLIST" README.md`
Expected: both matches found, section sits between `## Docker` and `## Security caveats`.

- [ ] **Step 3: Commit**

```bash
git add README.md
git commit -m "docs(readme): allowlist section"
```

---

### Task 6: Deploy and verify live

**Files:** none (operational).

**Interfaces:**
- Depends on: Tasks 1-5 merged on `master`.

- [ ] **Step 1: Restart the proxy with the new code**

The proxy runs locally (uvicorn or Docker, check with `make` targets or `docker compose ps` in the project root). Restart it the way it is currently run (`make run` or `docker compose up -d --build`).

- [ ] **Step 2: Verify health and behavior**

Run: `curl -s http://127.0.0.1:8055/health`
Expected: `{"status":"ok","detector_ready":true}`

Then send a probe through the proxy or check the next real Claude Code turn's events:

Run: `curl -s "http://127.0.0.1:8055/api/events?limit=10"`
Expected: no new PERSON events with values like "Docker", "Token", "Skill", or containing markdown characters.
