# pii-hole MVP Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build the pii-hole MVP: a local FastAPI proxy that anonymizes PII and secrets in Anthropic API requests, restores them in responses (including SSE streaming), keeps a local audit trail in SQLite, and exposes a Pi-hole-style dashboard.

**Architecture:** Single Python process (FastAPI). Requests to `/v1/messages` are anonymized via Presidio (FR+EN merged analysis) using a process-lifetime deterministic value→token vault; responses are detokenized (a sliding-buffer detokenizer handles SSE). Everything else is transparently forwarded to the upstream. An SQLite audit log records every masked value; a vanilla HTML dashboard reads it through two JSON endpoints.

**Tech Stack:** Python ≥3.11, FastAPI 0.139, httpx 0.28, presidio-analyzer 2.2.363 (spaCy `fr_core_news_lg` + `en_core_web_lg`), aiosqlite, uvicorn, pytest + pytest-asyncio + respx, Docker, GitHub Actions.

**Spec:** `docs/superpowers/specs/2026-07-09-pii-hole-design.md` (validated 2026-07-09). Dependency versions below verified against PyPI on 2026-07-09.

## Global Constraints

- Repo root: `/home/jerem/claude-scripts/pii-hole` (git already initialized, branch `master`).
- Python ≥3.11. Package name `piihole`, src layout (`src/piihole/`).
- License MIT. Code, comments-free style (self-documenting), commits in English (Conventional Commits).
- Env var prefix `PIIHOLE_`. Defaults: upstream `https://api.anthropic.com`, bind `127.0.0.1:8055`, retention 30 days, languages `fr,en`, models `fr_core_news_lg`/`en_core_web_lg`, detection timeout 2.0 s.
- Token format `[LABEL_N]` with labels: PERSON, EMAIL, PHONE, IP, IBAN, CARD, SECRET.
- Fail-open by default on detection failure (forward in clear + audit `DETECTION_FAILURE` + response header `X-Piihole-Bypassed: true`); `PIIHOLE_STRICT=1` returns 503 instead.
- The `x-api-key` header is forwarded, never stored, never logged.
- No real calls to Anthropic anywhere in the test suite (respx mocks).
- Local dev needs the spaCy models once: `make models`. CI uses the `md` models via `PIIHOLE_MODEL_FR`/`PIIHOLE_MODEL_EN`.

---

### Task 1: Scaffolding, packaging and Settings

**Files:**
- Create: `pyproject.toml`, `.gitignore`, `LICENSE`, `README.md`, `Makefile`
- Create: `src/piihole/__init__.py`, `src/piihole/config.py`
- Test: `tests/test_config.py`

**Interfaces:**
- Consumes: nothing (first task).
- Produces: `Settings` frozen dataclass with fields `upstream: str`, `host: str`, `port: int`, `strict: bool`, `db_path: str`, `retention_days: int`, `languages: tuple[str, ...]`, `model_fr: str`, `model_en: str`, `detection_timeout: float`, and classmethod `Settings.from_env() -> Settings`. All later tasks import it as `from piihole.config import Settings`.

- [ ] **Step 1: Create packaging files**

`pyproject.toml`:

```toml
[build-system]
requires = ["hatchling"]
build-backend = "hatchling.build"

[project]
name = "piihole"
version = "0.1.0"
description = "A Pi-hole for your AI prompts: local PII anonymization proxy for LLM APIs"
readme = "README.md"
license = "MIT"
requires-python = ">=3.11"
authors = [{ name = "Jeremie Samson" }]
dependencies = [
    "presidio-analyzer>=2.2.363",
    "fastapi>=0.115",
    "uvicorn>=0.30",
    "httpx>=0.28",
    "aiosqlite>=0.21",
]

[project.optional-dependencies]
dev = [
    "pytest>=8",
    "pytest-asyncio>=0.24",
    "respx>=0.22",
]

[project.scripts]
piihole = "piihole.cli:main"

[tool.hatch.build.targets.wheel]
packages = ["src/piihole"]

[tool.pytest.ini_options]
asyncio_mode = "auto"
testpaths = ["tests"]
```

`.gitignore`:

```
__pycache__/
*.egg-info/
.venv/
venv/
dist/
*.db
.pytest_cache/
```

`LICENSE`: standard MIT text, copyright line `Copyright (c) 2026 Jeremie Samson`.

`README.md` (placeholder for now, finalized in phase 2):

```markdown
# pii-hole

A Pi-hole for your AI prompts. Local proxy that strips PII and secrets from
your LLM API requests before they leave your machine, and puts them back in
the responses. Anthropic Messages API first.

## Quick start

    make install models
    piihole serve
    ANTHROPIC_BASE_URL=http://127.0.0.1:8055 claude

Dashboard: http://127.0.0.1:8055/dashboard
```

`Makefile`:

```make
.PHONY: install models test serve docker-build

install:
	pip install -e ".[dev]"

models:
	python -m spacy download fr_core_news_lg
	python -m spacy download en_core_web_lg

test:
	pytest -v

serve:
	piihole serve

docker-build:
	docker build -t piihole .
```

`src/piihole/__init__.py`:

```python
__version__ = "0.1.0"
```

- [ ] **Step 2: Write the failing test for Settings**

`tests/test_config.py`:

```python
from piihole.config import Settings


def test_defaults():
    s = Settings()
    assert s.upstream == "https://api.anthropic.com"
    assert s.host == "127.0.0.1"
    assert s.port == 8055
    assert s.strict is False
    assert s.retention_days == 30
    assert s.languages == ("fr", "en")
    assert s.model_fr == "fr_core_news_lg"
    assert s.model_en == "en_core_web_lg"
    assert s.detection_timeout == 2.0


def test_from_env(monkeypatch):
    monkeypatch.setenv("PIIHOLE_UPSTREAM", "https://example.test")
    monkeypatch.setenv("PIIHOLE_PORT", "9000")
    monkeypatch.setenv("PIIHOLE_STRICT", "1")
    monkeypatch.setenv("PIIHOLE_LANGUAGES", "en")
    monkeypatch.setenv("PIIHOLE_RETENTION_DAYS", "7")
    s = Settings.from_env()
    assert s.upstream == "https://example.test"
    assert s.port == 9000
    assert s.strict is True
    assert s.languages == ("en",)
    assert s.retention_days == 7
```

- [ ] **Step 3: Install and run the test to verify it fails**

Run: `cd /home/jerem/claude-scripts/pii-hole && pip install -e ".[dev]" && pytest tests/test_config.py -v`
Expected: FAIL (ModuleNotFoundError: piihole.config).

- [ ] **Step 4: Implement Settings**

`src/piihole/config.py`:

```python
from __future__ import annotations

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    upstream: str = "https://api.anthropic.com"
    host: str = "127.0.0.1"
    port: int = 8055
    strict: bool = False
    db_path: str = "./piihole.db"
    retention_days: int = 30
    languages: tuple[str, ...] = ("fr", "en")
    model_fr: str = "fr_core_news_lg"
    model_en: str = "en_core_web_lg"
    detection_timeout: float = 2.0

    @classmethod
    def from_env(cls) -> Settings:
        return cls(
            upstream=os.getenv("PIIHOLE_UPSTREAM", cls.upstream),
            host=os.getenv("PIIHOLE_HOST", cls.host),
            port=int(os.getenv("PIIHOLE_PORT", str(cls.port))),
            strict=os.getenv("PIIHOLE_STRICT", "0") == "1",
            db_path=os.getenv("PIIHOLE_DB_PATH", cls.db_path),
            retention_days=int(os.getenv("PIIHOLE_RETENTION_DAYS", str(cls.retention_days))),
            languages=tuple(
                lang.strip()
                for lang in os.getenv("PIIHOLE_LANGUAGES", ",".join(cls.languages)).split(",")
                if lang.strip()
            ),
            model_fr=os.getenv("PIIHOLE_MODEL_FR", cls.model_fr),
            model_en=os.getenv("PIIHOLE_MODEL_EN", cls.model_en),
        )
```

- [ ] **Step 5: Run tests to verify they pass**

Run: `pytest tests/test_config.py -v`
Expected: 2 passed.

- [ ] **Step 6: Commit**

```bash
git add pyproject.toml .gitignore LICENSE README.md Makefile src tests
git commit -m "feat: project scaffolding and settings"
```

---

### Task 2: TokenVault (deterministic mapping)

**Files:**
- Create: `src/piihole/mapping.py`
- Test: `tests/test_mapping.py`

**Interfaces:**
- Consumes: nothing.
- Produces: `TokenVault` with `tokenize(value: str, entity_type: str) -> str`, `resolve(token: str) -> str | None`, `detokenize(text: str) -> str`. Module constants `TOKEN_RE: re.Pattern[str]`, `ENTITY_LABELS: dict[str, str]` (maps Presidio entity names `PERSON`, `EMAIL_ADDRESS`, `PHONE_NUMBER`, `IP_ADDRESS`, `IBAN_CODE`, `CREDIT_CARD`, `SECRET` to short labels). Used by detector, stream, proxy.

- [ ] **Step 1: Write the failing tests**

`tests/test_mapping.py`:

```python
from piihole.mapping import TOKEN_RE, TokenVault


def test_same_value_same_token():
    vault = TokenVault()
    t1 = vault.tokenize("jean.dupont@example.com", "EMAIL_ADDRESS")
    t2 = vault.tokenize("jean.dupont@example.com", "EMAIL_ADDRESS")
    assert t1 == t2 == "[EMAIL_1]"


def test_counters_are_per_label():
    vault = TokenVault()
    assert vault.tokenize("Jean Dupont", "PERSON") == "[PERSON_1]"
    assert vault.tokenize("a@b.fr", "EMAIL_ADDRESS") == "[EMAIL_1]"
    assert vault.tokenize("Marie Curie", "PERSON") == "[PERSON_2]"


def test_resolve_and_detokenize():
    vault = TokenVault()
    token = vault.tokenize("192.168.1.12", "IP_ADDRESS")
    assert vault.resolve(token) == "192.168.1.12"
    assert vault.resolve("[IP_99]") is None
    text = f"ping {token} then {token} again, keep [IP_99] as is"
    assert vault.detokenize(text) == (
        "ping 192.168.1.12 then 192.168.1.12 again, keep [IP_99] as is"
    )


def test_token_re_matches_all_labels():
    for label in ("PERSON", "EMAIL", "PHONE", "IP", "IBAN", "CARD", "SECRET"):
        assert TOKEN_RE.fullmatch(f"[{label}_12]")
    assert not TOKEN_RE.fullmatch("[FOO_1]")
    assert not TOKEN_RE.fullmatch("[PERSON_]")
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest tests/test_mapping.py -v`
Expected: FAIL (ModuleNotFoundError: piihole.mapping).

- [ ] **Step 3: Implement TokenVault**

`src/piihole/mapping.py`:

```python
from __future__ import annotations

import re
from collections import defaultdict
from threading import Lock

ENTITY_LABELS: dict[str, str] = {
    "PERSON": "PERSON",
    "EMAIL_ADDRESS": "EMAIL",
    "PHONE_NUMBER": "PHONE",
    "IP_ADDRESS": "IP",
    "IBAN_CODE": "IBAN",
    "CREDIT_CARD": "CARD",
    "SECRET": "SECRET",
}

TOKEN_RE = re.compile(r"\[(?:" + "|".join(set(ENTITY_LABELS.values())) + r")_\d+\]")


class TokenVault:
    def __init__(self) -> None:
        self._by_value: dict[str, str] = {}
        self._by_token: dict[str, str] = {}
        self._counters: dict[str, int] = defaultdict(int)
        self._lock = Lock()

    def tokenize(self, value: str, entity_type: str) -> str:
        label = ENTITY_LABELS[entity_type]
        with self._lock:
            token = self._by_value.get(value)
            if token is None:
                self._counters[label] += 1
                token = f"[{label}_{self._counters[label]}]"
                self._by_value[value] = token
                self._by_token[token] = value
            return token

    def resolve(self, token: str) -> str | None:
        return self._by_token.get(token)

    def detokenize(self, text: str) -> str:
        return TOKEN_RE.sub(lambda m: self._by_token.get(m.group(0), m.group(0)), text)
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `pytest tests/test_mapping.py -v`
Expected: 4 passed.

- [ ] **Step 5: Commit**

```bash
git add src/piihole/mapping.py tests/test_mapping.py
git commit -m "feat: deterministic token vault"
```

---

### Task 3: StreamDetokenizer (sliding buffer)

**Files:**
- Create: `src/piihole/stream.py`
- Test: `tests/test_stream.py`

**Interfaces:**
- Consumes: `TokenVault` from Task 2 (`vault.detokenize`).
- Produces: `StreamDetokenizer(vault)` with `feed(text: str) -> str` (returns releasable text, may hold a suffix) and `flush() -> str` (returns whatever is still held). Used by the proxy streaming path (Task 9).

- [ ] **Step 1: Write the failing tests**

`tests/test_stream.py`:

```python
from piihole.mapping import TokenVault
from piihole.stream import StreamDetokenizer


def make_vault() -> TokenVault:
    vault = TokenVault()
    vault.tokenize("Jean Dupont", "PERSON")
    return vault


def test_token_split_across_two_chunks():
    detok = StreamDetokenizer(make_vault())
    out = detok.feed("Bonjour [PER")
    assert out == "Bonjour "
    out += detok.feed("SON_1], ça va ?")
    assert out == "Bonjour Jean Dupont, ça va ?"
    assert detok.flush() == ""


def test_token_at_start_and_end_of_stream():
    detok = StreamDetokenizer(make_vault())
    assert detok.feed("[PERSON_1] est là") == "Jean Dupont est là"
    held = detok.feed("au revoir [PERSON_1]")
    assert held + detok.flush() == "au revoir Jean Dupont"


def test_false_start_is_released():
    detok = StreamDetokenizer(make_vault())
    out = detok.feed("voir [Note") + detok.feed("] finale")
    assert out == "voir [Note] finale"


def test_unknown_complete_token_passes_through():
    detok = StreamDetokenizer(make_vault())
    assert detok.feed("x [PERSON_42] y") == "x [PERSON_42] y"


def test_flush_releases_pending_suffix():
    detok = StreamDetokenizer(make_vault())
    assert detok.feed("fin [PERS") == "fin "
    assert detok.flush() == "[PERS"


def test_oversized_bracket_run_is_released():
    detok = StreamDetokenizer(make_vault())
    text = "tableau [" + "A" * 40
    assert detok.feed(text) == text
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest tests/test_stream.py -v`
Expected: FAIL (ModuleNotFoundError: piihole.stream).

- [ ] **Step 3: Implement StreamDetokenizer**

`src/piihole/stream.py`:

```python
from __future__ import annotations

import re

from .mapping import TokenVault

MAX_TOKEN_LEN = 24
_PARTIAL_RE = re.compile(r"\[[A-Z]{0,6}(?:_\d{0,10})?$")


class StreamDetokenizer:
    def __init__(self, vault: TokenVault) -> None:
        self._vault = vault
        self._pending = ""

    def feed(self, text: str) -> str:
        buf = self._vault.detokenize(self._pending + text)
        start = buf.rfind("[")
        if start != -1:
            candidate = buf[start:]
            if len(candidate) <= MAX_TOKEN_LEN and _PARTIAL_RE.fullmatch(candidate):
                self._pending = candidate
                return buf[:start]
        self._pending = ""
        return buf

    def flush(self) -> str:
        out, self._pending = self._pending, ""
        return out
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `pytest tests/test_stream.py -v`
Expected: 6 passed.

- [ ] **Step 5: Commit**

```bash
git add src/piihole/stream.py tests/test_stream.py
git commit -m "feat: sliding-buffer stream detokenizer"
```

---

### Task 4: AuditLog (SQLite trace)

**Files:**
- Create: `src/piihole/audit.py`
- Test: `tests/test_audit.py`

**Interfaces:**
- Consumes: nothing.
- Produces: `AuditLog(db_path: str, retention_days: int)` with async methods `open()`, `close()`, `record(request_id: str, entity_type: str, value: str, token: str, lang: str | None, direction: str)`, `record_failure(request_id: str, reason: str)`, `purge() -> int`, `stats() -> dict`, `recent(limit: int = 50, offset: int = 0) -> list[dict]`. `stats()` returns `{"total_events": int, "failures": int, "by_type": {entity_type: count}}`. Used by proxy (Task 8) and dashboard (Task 10).

- [ ] **Step 1: Write the failing tests**

`tests/test_audit.py`:

```python
import os
import stat

from piihole.audit import AuditLog


async def test_record_and_recent(tmp_path):
    log = AuditLog(str(tmp_path / "audit.db"), retention_days=30)
    await log.open()
    await log.record("req1", "EMAIL_ADDRESS", "a@b.fr", "[EMAIL_1]", "fr", "request")
    await log.record("req1", "PERSON", "Jean Dupont", "[PERSON_1]", "fr", "request")
    rows = await log.recent(limit=10)
    assert len(rows) == 2
    assert rows[0]["entity_type"] == "PERSON"
    assert rows[0]["value"] == "Jean Dupont"
    assert rows[0]["direction"] == "request"
    await log.close()


async def test_file_permissions_600(tmp_path):
    path = tmp_path / "audit.db"
    log = AuditLog(str(path), retention_days=30)
    await log.open()
    mode = stat.S_IMODE(os.stat(path).st_mode)
    assert mode == 0o600
    await log.close()


async def test_stats_and_failures(tmp_path):
    log = AuditLog(str(tmp_path / "audit.db"), retention_days=30)
    await log.open()
    await log.record("r1", "EMAIL_ADDRESS", "a@b.fr", "[EMAIL_1]", "fr", "request")
    await log.record("r2", "EMAIL_ADDRESS", "c@d.fr", "[EMAIL_2]", "en", "request")
    await log.record_failure("r3", "TimeoutError()")
    s = await log.stats()
    assert s["total_events"] == 3
    assert s["failures"] == 1
    assert s["by_type"]["EMAIL_ADDRESS"] == 2
    await log.close()


async def test_purge_removes_old_rows(tmp_path):
    log = AuditLog(str(tmp_path / "audit.db"), retention_days=30)
    await log.open()
    await log.record("r1", "PERSON", "Jean", "[PERSON_1]", "fr", "request")
    await log._db.execute(
        "UPDATE events SET ts = '2020-01-01T00:00:00+00:00'"
    )
    await log._db.commit()
    assert await log.purge() == 1
    assert await log.recent() == []
    await log.close()
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest tests/test_audit.py -v`
Expected: FAIL (ModuleNotFoundError: piihole.audit).

- [ ] **Step 3: Implement AuditLog**

`src/piihole/audit.py`:

```python
from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone

import aiosqlite

SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    request_id TEXT NOT NULL,
    entity_type TEXT NOT NULL,
    value TEXT,
    token TEXT,
    lang TEXT,
    direction TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_events_ts ON events (ts);
"""


class AuditLog:
    def __init__(self, db_path: str, retention_days: int) -> None:
        self.db_path = db_path
        self.retention_days = retention_days
        self._db: aiosqlite.Connection | None = None

    async def open(self) -> None:
        self._db = await aiosqlite.connect(self.db_path)
        self._db.row_factory = aiosqlite.Row
        await self._db.executescript(SCHEMA)
        await self._db.commit()
        os.chmod(self.db_path, 0o600)

    async def close(self) -> None:
        if self._db is not None:
            await self._db.close()
            self._db = None

    async def record(
        self,
        request_id: str,
        entity_type: str,
        value: str,
        token: str,
        lang: str | None,
        direction: str,
    ) -> None:
        await self._db.execute(
            "INSERT INTO events (ts, request_id, entity_type, value, token, lang, direction)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                datetime.now(timezone.utc).isoformat(),
                request_id,
                entity_type,
                value,
                token,
                lang,
                direction,
            ),
        )
        await self._db.commit()

    async def record_failure(self, request_id: str, reason: str) -> None:
        await self.record(request_id, "DETECTION_FAILURE", reason, "", None, "request")

    async def purge(self) -> int:
        cutoff = (
            datetime.now(timezone.utc) - timedelta(days=self.retention_days)
        ).isoformat()
        cursor = await self._db.execute("DELETE FROM events WHERE ts < ?", (cutoff,))
        await self._db.commit()
        return cursor.rowcount

    async def stats(self) -> dict:
        total = (await (await self._db.execute("SELECT COUNT(*) FROM events")).fetchone())[0]
        failures = (
            await (
                await self._db.execute(
                    "SELECT COUNT(*) FROM events WHERE entity_type = 'DETECTION_FAILURE'"
                )
            ).fetchone()
        )[0]
        by_type: dict[str, int] = {}
        async with self._db.execute(
            "SELECT entity_type, COUNT(*) AS n FROM events GROUP BY entity_type"
        ) as cursor:
            async for row in cursor:
                by_type[row["entity_type"]] = row["n"]
        return {"total_events": total, "failures": failures, "by_type": by_type}

    async def recent(self, limit: int = 50, offset: int = 0) -> list[dict]:
        async with self._db.execute(
            "SELECT ts, request_id, entity_type, value, token, lang, direction"
            " FROM events ORDER BY id DESC LIMIT ? OFFSET ?",
            (limit, offset),
        ) as cursor:
            return [dict(row) async for row in cursor]
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `pytest tests/test_audit.py -v`
Expected: 4 passed.

- [ ] **Step 5: Commit**

```bash
git add src/piihole/audit.py tests/test_audit.py
git commit -m "feat: sqlite audit log with retention purge"
```

---

### Task 5: Payload walkers (request/response body transforms)

**Files:**
- Create: `src/piihole/payload.py`
- Test: `tests/test_payload.py`

**Interfaces:**
- Consumes: nothing (pure functions; the transform callable is injected).
- Produces: `transform_request(body: dict, transform: Callable[[str], str]) -> dict` (applies transform to `system` and every text/tool_result block of `messages`) and `transform_response(body: dict, transform: Callable[[str], str]) -> dict` (applies transform to `content[].text`). Inputs are never mutated. Used by proxy (Tasks 8-9).

- [ ] **Step 1: Write the failing tests**

`tests/test_payload.py`:

```python
from piihole.payload import transform_request, transform_response

UPPER = str.upper


def test_transform_request_string_content_and_system():
    body = {
        "model": "claude-sonnet-5",
        "system": "be nice",
        "messages": [{"role": "user", "content": "hello"}],
    }
    out = transform_request(body, UPPER)
    assert out["system"] == "BE NICE"
    assert out["messages"][0]["content"] == "HELLO"
    assert body["messages"][0]["content"] == "hello"


def test_transform_request_blocks_and_tool_results():
    body = {
        "system": [{"type": "text", "text": "sys"}],
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": "hi"},
                    {
                        "type": "tool_result",
                        "tool_use_id": "t1",
                        "content": [{"type": "text", "text": "result"}],
                    },
                    {
                        "type": "tool_result",
                        "tool_use_id": "t2",
                        "content": "raw result",
                    },
                ],
            }
        ],
    }
    out = transform_request(body, UPPER)
    assert out["system"][0]["text"] == "SYS"
    blocks = out["messages"][0]["content"]
    assert blocks[0]["text"] == "HI"
    assert blocks[1]["content"][0]["text"] == "RESULT"
    assert blocks[2]["content"] == "RAW RESULT"


def test_transform_request_leaves_non_text_untouched():
    body = {
        "messages": [
            {
                "role": "assistant",
                "content": [{"type": "tool_use", "id": "t1", "name": "x", "input": {"a": 1}}],
            }
        ]
    }
    out = transform_request(body, UPPER)
    assert out["messages"][0]["content"][0]["input"] == {"a": 1}


def test_transform_response():
    body = {
        "content": [
            {"type": "text", "text": "hello"},
            {"type": "tool_use", "id": "t1", "name": "x", "input": {}},
        ]
    }
    out = transform_response(body, UPPER)
    assert out["content"][0]["text"] == "HELLO"
    assert out["content"][1]["name"] == "x"
    assert body["content"][0]["text"] == "hello"
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest tests/test_payload.py -v`
Expected: FAIL (ModuleNotFoundError: piihole.payload).

- [ ] **Step 3: Implement the walkers**

`src/piihole/payload.py`:

```python
from __future__ import annotations

from collections.abc import Callable

Transform = Callable[[str], str]


def transform_request(body: dict, transform: Transform) -> dict:
    out = dict(body)
    system = out.get("system")
    if isinstance(system, str):
        out["system"] = transform(system)
    elif isinstance(system, list):
        out["system"] = [_block(b, transform) for b in system]
    messages = out.get("messages")
    if isinstance(messages, list):
        out["messages"] = [_message(m, transform) for m in messages]
    return out


def transform_response(body: dict, transform: Transform) -> dict:
    out = dict(body)
    content = out.get("content")
    if isinstance(content, list):
        out["content"] = [_block(b, transform) for b in content]
    return out


def _message(message: dict, transform: Transform) -> dict:
    out = dict(message)
    content = out.get("content")
    if isinstance(content, str):
        out["content"] = transform(content)
    elif isinstance(content, list):
        out["content"] = [_block(b, transform) for b in content]
    return out


def _block(block: object, transform: Transform) -> object:
    if not isinstance(block, dict):
        return block
    out = dict(block)
    if isinstance(out.get("text"), str):
        out["text"] = transform(out["text"])
    if out.get("type") == "tool_result":
        content = out.get("content")
        if isinstance(content, str):
            out["content"] = transform(content)
        elif isinstance(content, list):
            out["content"] = [_block(b, transform) for b in content]
    return out
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `pytest tests/test_payload.py -v`
Expected: 4 passed.

- [ ] **Step 5: Commit**

```bash
git add src/piihole/payload.py tests/test_payload.py
git commit -m "feat: request/response payload walkers"
```

---

### Task 6: Detector (Presidio FR+EN + secrets)

**Files:**
- Create: `src/piihole/detector.py`
- Test: `tests/test_detector.py`
- Modify: `tests/conftest.py` (create it)

**Interfaces:**
- Consumes: `Settings` (Task 1), `TokenVault` (Task 2).
- Produces: `Detection` dataclass (`value: str`, `token: str`, `entity_type: str`, `lang: str`) and `Detector(settings)` with `anonymize(text: str, vault: TokenVault) -> tuple[str, list[Detection]]`. The detector is stateless with respect to conversations; the vault carries the state. Used by proxy (Task 8).

**Prerequisite:** spaCy models must be installed locally: `make models` (or set `PIIHOLE_MODEL_FR=fr_core_news_md` / `PIIHOLE_MODEL_EN=en_core_web_md` with the md models installed). Model loading takes ~20 s, so the detector fixture is session-scoped.

- [ ] **Step 1: Write conftest and the failing tests**

`tests/conftest.py`:

```python
import pytest

from piihole.config import Settings
from piihole.detector import Detector


@pytest.fixture(scope="session")
def detector() -> Detector:
    return Detector(Settings.from_env())
```

`tests/test_detector.py`:

```python
from piihole.mapping import TokenVault


def test_detects_french_person_and_email(detector):
    vault = TokenVault()
    text = "Contacte Jean Dupont sur jean.dupont@example.com pour le dossier."
    out, detections = detector.anonymize(text, vault)
    types = {d.entity_type for d in detections}
    assert "EMAIL_ADDRESS" in types
    assert "PERSON" in types
    assert "jean.dupont@example.com" not in out
    assert "Jean Dupont" not in out


def test_detects_secrets(detector):
    vault = TokenVault()
    text = (
        "key=sk-ant-abc123def456ghi789 gh=ghp_abcdefghij1234567890 "
        "aws=AKIAIOSFODNN7EXAMPLE"
    )
    out, detections = detector.anonymize(text, vault)
    assert {d.entity_type for d in detections} == {"SECRET"}
    assert len(detections) == 3
    assert "sk-ant-abc123def456ghi789" not in out
    assert "AKIAIOSFODNN7EXAMPLE" not in out


def test_detects_ip_address(detector):
    vault = TokenVault()
    out, detections = detector.anonymize("ssh vers 94.23.250.194 depuis chez moi", vault)
    assert any(d.entity_type == "IP_ADDRESS" for d in detections)
    assert "94.23.250.194" not in out


def test_deterministic_across_calls(detector):
    vault = TokenVault()
    out1, _ = detector.anonymize("email: jean.dupont@example.com", vault)
    out2, _ = detector.anonymize("relance jean.dupont@example.com stp", vault)
    token = [t for t in out1.split() if t.startswith("[EMAIL")][0]
    assert token in out2


def test_clean_text_passes_through(detector):
    vault = TokenVault()
    text = "Refactor the parser to use v1.2.3 of the library."
    out, detections = detector.anonymize(text, vault)
    assert out == text
    assert detections == []
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest tests/test_detector.py -v`
Expected: FAIL (ModuleNotFoundError: piihole.detector).

- [ ] **Step 3: Implement the Detector**

`src/piihole/detector.py`:

```python
from __future__ import annotations

from dataclasses import dataclass

from presidio_analyzer import AnalyzerEngine, Pattern, PatternRecognizer
from presidio_analyzer.nlp_engine import NlpEngineProvider

from .config import Settings
from .mapping import TokenVault

PRESIDIO_ENTITIES = [
    "PERSON",
    "EMAIL_ADDRESS",
    "PHONE_NUMBER",
    "IP_ADDRESS",
    "IBAN_CODE",
    "CREDIT_CARD",
]

SECRET_PATTERNS = [
    Pattern("api-key-sk", r"\bsk-[A-Za-z0-9_\-]{16,}\b", 0.9),
    Pattern(
        "github-token",
        r"\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})\b",
        0.9,
    ),
    Pattern("aws-access-key", r"\bAKIA[0-9A-Z]{16}\b", 0.9),
    Pattern("jwt", r"\beyJ[A-Za-z0-9_\-]+\.eyJ[A-Za-z0-9_\-]+\.[A-Za-z0-9_\-]+\b", 0.9),
    Pattern("password-assignment", r"(?i)\bpassword\s*[=:]\s*[^\s'\"]+", 0.8),
]


@dataclass(frozen=True)
class Detection:
    value: str
    token: str
    entity_type: str
    lang: str


class Detector:
    def __init__(self, settings: Settings) -> None:
        models = []
        model_by_lang = {"fr": settings.model_fr, "en": settings.model_en}
        for lang in settings.languages:
            models.append({"lang_code": lang, "model_name": model_by_lang[lang]})
        provider = NlpEngineProvider(
            nlp_configuration={"nlp_engine_name": "spacy", "models": models}
        )
        self._analyzer = AnalyzerEngine(
            nlp_engine=provider.create_engine(),
            supported_languages=list(settings.languages),
        )
        for lang in settings.languages:
            self._analyzer.registry.add_recognizer(
                PatternRecognizer(
                    supported_entity="SECRET",
                    patterns=SECRET_PATTERNS,
                    supported_language=lang,
                )
            )
        self._languages = settings.languages

    def anonymize(self, text: str, vault: TokenVault) -> tuple[str, list[Detection]]:
        candidates = []
        for lang in self._languages:
            for result in self._analyzer.analyze(
                text=text,
                language=lang,
                entities=PRESIDIO_ENTITIES + ["SECRET"],
            ):
                candidates.append((result, lang))
        kept = self._merge_overlaps(candidates)
        detections: list[Detection] = []
        out = text
        for result, lang in sorted(kept, key=lambda item: item[0].start, reverse=True):
            value = text[result.start : result.end]
            token = vault.tokenize(value, result.entity_type)
            out = out[: result.start] + token + out[result.end :]
            detections.append(Detection(value, token, result.entity_type, lang))
        return out, detections

    @staticmethod
    def _merge_overlaps(candidates: list) -> list:
        kept: list = []
        for result, lang in sorted(
            candidates, key=lambda item: item[0].score, reverse=True
        ):
            overlaps = any(
                not (result.end <= other.start or result.start >= other.end)
                for other, _ in kept
            )
            if not overlaps:
                kept.append((result, lang))
        return kept
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `pytest tests/test_detector.py -v`
Expected: 5 passed (first run is slow: model loading). If a NER-dependent assertion fails (e.g. PERSON not detected), adjust the sentence to a clearer subject-verb context, not the assertion itself; the regex-based assertions (EMAIL, SECRET, IP) must never be weakened.

- [ ] **Step 5: Run the full suite**

Run: `pytest -v`
Expected: all tests from Tasks 1-6 pass.

- [ ] **Step 6: Commit**

```bash
git add src/piihole/detector.py tests/test_detector.py tests/conftest.py
git commit -m "feat: presidio detector with fr/en merge and secret recognizers"
```

---

### Task 7: Proxy skeleton (app factory, health, pass-through)

**Files:**
- Create: `src/piihole/proxy.py`
- Test: `tests/test_proxy_passthrough.py`
- Modify: `tests/conftest.py`

**Interfaces:**
- Consumes: `Settings`, `TokenVault`, `AuditLog`, `Detector` (via injection for tests).
- Produces: `create_app(settings: Settings, detector=None, vault: TokenVault | None = None) -> FastAPI`. App state: `app.state.settings`, `app.state.vault`, `app.state.audit`, `app.state.detector`, `app.state.client` (httpx.AsyncClient with `base_url=settings.upstream`). Routes: `GET /health`, catch-all `/{path:path}` pass-through. Tasks 8-10 add routes to this same factory. A fake detector must expose `anonymize(text, vault) -> tuple[str, list[Detection]]`.

- [ ] **Step 1: Add proxy fixtures to conftest**

Append to `tests/conftest.py`:

```python
from piihole.detector import Detection
from piihole.mapping import TokenVault


class FakeDetector:
    def anonymize(self, text: str, vault: TokenVault):
        detections = []
        for value, entity_type in (
            ("jean.dupont@example.com", "EMAIL_ADDRESS"),
            ("Jean Dupont", "PERSON"),
        ):
            if value in text:
                token = vault.tokenize(value, entity_type)
                text = text.replace(value, token)
                detections.append(Detection(value, token, entity_type, "fr"))
        return text, detections


class FailingDetector:
    def anonymize(self, text: str, vault: TokenVault):
        raise RuntimeError("boom")


@pytest.fixture
def app_settings(tmp_path) -> Settings:
    return Settings(db_path=str(tmp_path / "audit.db"))
```

Note: with this import in conftest, every test run now loads `piihole.detector`, which imports presidio (fast, models are NOT loaded at import time; only the session `detector` fixture loads them, and only for tests that request it).

- [ ] **Step 2: Write the failing tests**

`tests/test_proxy_passthrough.py`:

```python
import httpx
import respx
from fastapi.testclient import TestClient

from piihole.proxy import create_app

from .conftest import FakeDetector


@respx.mock
def test_health(app_settings):
    app = create_app(app_settings, detector=FakeDetector())
    with TestClient(app) as client:
        resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok", "detector_ready": True}


@respx.mock
def test_passthrough_forwards_other_routes(app_settings):
    route = respx.post("https://api.anthropic.com/v1/messages/count_tokens").mock(
        return_value=httpx.Response(200, json={"input_tokens": 42})
    )
    app = create_app(app_settings, detector=FakeDetector())
    with TestClient(app) as client:
        resp = client.post(
            "/v1/messages/count_tokens",
            json={"model": "claude-sonnet-5", "messages": []},
            headers={"x-api-key": "sk-test"},
        )
    assert resp.status_code == 200
    assert resp.json() == {"input_tokens": 42}
    assert route.calls.last.request.headers["x-api-key"] == "sk-test"


@respx.mock
def test_passthrough_relays_upstream_errors(app_settings):
    respx.get("https://api.anthropic.com/v1/models").mock(
        return_value=httpx.Response(429, json={"error": "rate_limited"})
    )
    app = create_app(app_settings, detector=FakeDetector())
    with TestClient(app) as client:
        resp = client.get("/v1/models")
    assert resp.status_code == 429
```

- [ ] **Step 3: Run tests to verify they fail**

Run: `pytest tests/test_proxy_passthrough.py -v`
Expected: FAIL (ModuleNotFoundError: piihole.proxy).

- [ ] **Step 4: Implement the app factory**

`src/piihole/proxy.py`:

```python
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI, Request, Response

from .audit import AuditLog
from .config import Settings
from .mapping import TokenVault

HOP_HEADERS = {
    "host",
    "content-length",
    "connection",
    "keep-alive",
    "transfer-encoding",
    "accept-encoding",
}

RESPONSE_SKIP_HEADERS = {
    "content-encoding",
    "transfer-encoding",
    "content-length",
    "connection",
}


def create_app(
    settings: Settings,
    detector=None,
    vault: TokenVault | None = None,
) -> FastAPI:
    vault = vault or TokenVault()
    audit = AuditLog(settings.db_path, settings.retention_days)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        await audit.open()
        await audit.purge()

        async def purge_daily():
            while True:
                await asyncio.sleep(86400)
                await audit.purge()

        purge_task = asyncio.create_task(purge_daily())
        app.state.client = httpx.AsyncClient(
            base_url=settings.upstream,
            timeout=httpx.Timeout(600.0, connect=10.0),
        )
        if app.state.detector is None:
            from .detector import Detector

            app.state.detector = Detector(settings)
        yield
        purge_task.cancel()
        await app.state.client.aclose()
        await audit.close()

    app = FastAPI(lifespan=lifespan)
    app.state.settings = settings
    app.state.vault = vault
    app.state.audit = audit
    app.state.detector = detector

    @app.get("/health")
    async def health():
        return {"status": "ok", "detector_ready": app.state.detector is not None}

    @app.api_route(
        "/{path:path}",
        methods=["GET", "POST", "PUT", "DELETE", "PATCH", "OPTIONS"],
    )
    async def passthrough(path: str, request: Request):
        upstream = await app.state.client.request(
            request.method,
            "/" + path,
            content=await request.body(),
            headers=forward_headers(request),
            params=request.query_params,
        )
        return Response(
            content=upstream.content,
            status_code=upstream.status_code,
            headers={
                k: v
                for k, v in upstream.headers.items()
                if k.lower() not in RESPONSE_SKIP_HEADERS
            },
        )

    return app


def forward_headers(request: Request) -> dict[str, str]:
    return {
        k: v for k, v in request.headers.items() if k.lower() not in HOP_HEADERS
    }
```

- [ ] **Step 5: Run tests to verify they pass**

Run: `pytest tests/test_proxy_passthrough.py -v`
Expected: 3 passed.

- [ ] **Step 6: Commit**

```bash
git add src/piihole/proxy.py tests/test_proxy_passthrough.py tests/conftest.py
git commit -m "feat: proxy app factory with health and transparent pass-through"
```

---

### Task 8: /v1/messages non-streaming (anonymize, forward, detokenize, audit, fail modes)

**Files:**
- Modify: `src/piihole/proxy.py`
- Test: `tests/test_proxy_messages.py`

**Interfaces:**
- Consumes: everything from Tasks 1-7.
- Produces: `POST /v1/messages` route registered BEFORE the catch-all. Also `anonymize_body(detector, vault, body) -> tuple[dict, list[Detection]]` module function reused by Task 9.

- [ ] **Step 1: Write the failing tests**

`tests/test_proxy_messages.py`:

```python
import json

import httpx
import respx
from fastapi.testclient import TestClient

from piihole.proxy import create_app

from .conftest import FailingDetector, FakeDetector

UPSTREAM = "https://api.anthropic.com/v1/messages"


def upstream_reply(token_text: str) -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "id": "msg_1",
            "type": "message",
            "role": "assistant",
            "content": [{"type": "text", "text": token_text}],
        },
    )


@respx.mock
def test_anonymizes_request_and_detokenizes_response(app_settings):
    route = respx.post(UPSTREAM).mock(
        return_value=upstream_reply("Je réponds à [EMAIL_1] au sujet de [PERSON_1].")
    )
    app = create_app(app_settings, detector=FakeDetector())
    with TestClient(app) as client:
        resp = client.post(
            "/v1/messages",
            json={
                "model": "claude-sonnet-5",
                "messages": [
                    {
                        "role": "user",
                        "content": "Écris à jean.dupont@example.com de la part de Jean Dupont",
                    }
                ],
            },
            headers={"x-api-key": "sk-test"},
        )
    sent = json.loads(route.calls.last.request.content)
    assert "jean.dupont@example.com" not in json.dumps(sent)
    assert "[EMAIL_1]" in sent["messages"][0]["content"]
    body = resp.json()
    assert body["content"][0]["text"] == (
        "Je réponds à jean.dupont@example.com au sujet de Jean Dupont."
    )
    assert "X-Piihole-Bypassed" not in resp.headers


@respx.mock
def test_audit_records_masked_values(app_settings):
    respx.post(UPSTREAM).mock(return_value=upstream_reply("ok"))
    app = create_app(app_settings, detector=FakeDetector())
    with TestClient(app) as client:
        client.post(
            "/v1/messages",
            json={
                "model": "claude-sonnet-5",
                "messages": [
                    {"role": "user", "content": "mail: jean.dupont@example.com"}
                ],
            },
        )
    import asyncio

    from piihole.audit import AuditLog

    async def read():
        log = AuditLog(app_settings.db_path, 30)
        await log.open()
        rows = await log.recent()
        await log.close()
        return rows

    rows = asyncio.run(read())
    assert len(rows) == 1
    assert rows[0]["value"] == "jean.dupont@example.com"
    assert rows[0]["token"] == "[EMAIL_1]"
    assert rows[0]["direction"] == "request"


@respx.mock
def test_fail_open_forwards_in_clear_with_header(app_settings):
    route = respx.post(UPSTREAM).mock(return_value=upstream_reply("ok"))
    app = create_app(app_settings, detector=FailingDetector())
    with TestClient(app) as client:
        resp = client.post(
            "/v1/messages",
            json={
                "model": "claude-sonnet-5",
                "messages": [
                    {"role": "user", "content": "mail: jean.dupont@example.com"}
                ],
            },
        )
    assert resp.status_code == 200
    assert resp.headers["X-Piihole-Bypassed"] == "true"
    sent = json.loads(route.calls.last.request.content)
    assert "jean.dupont@example.com" in sent["messages"][0]["content"]


@respx.mock
def test_strict_mode_returns_503(app_settings):
    from dataclasses import replace

    respx.post(UPSTREAM).mock(return_value=upstream_reply("ok"))
    app = create_app(replace(app_settings, strict=True), detector=FailingDetector())
    with TestClient(app) as client:
        resp = client.post(
            "/v1/messages",
            json={"model": "claude-sonnet-5", "messages": [{"role": "user", "content": "x"}]},
        )
    assert resp.status_code == 503
    assert resp.json()["error"]["type"] == "piihole_detection_error"


@respx.mock
def test_upstream_error_is_relayed(app_settings):
    respx.post(UPSTREAM).mock(
        return_value=httpx.Response(529, json={"error": {"type": "overloaded_error"}})
    )
    app = create_app(app_settings, detector=FakeDetector())
    with TestClient(app) as client:
        resp = client.post(
            "/v1/messages",
            json={"model": "claude-sonnet-5", "messages": [{"role": "user", "content": "x"}]},
        )
    assert resp.status_code == 529
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest tests/test_proxy_messages.py -v`
Expected: FAIL — the requests hit the catch-all pass-through, so the anonymization assertions fail (e.g. `"[EMAIL_1]" in sent...` raises AssertionError).

- [ ] **Step 3: Implement the messages route**

In `src/piihole/proxy.py`, add imports at the top:

```python
import asyncio
import uuid

from fastapi.responses import JSONResponse

from .payload import transform_request, transform_response
```

Add the module-level helper (after `forward_headers`):

```python
def anonymize_body(detector, vault: TokenVault, body: dict):
    detections = []

    def transform(text: str) -> str:
        out, found = detector.anonymize(text, vault)
        detections.extend(found)
        return out

    return transform_request(body, transform), detections
```

Inside `create_app`, register BEFORE the catch-all route:

```python
    @app.post("/v1/messages")
    async def messages(request: Request):
        request_id = uuid.uuid4().hex
        body = await request.json()
        bypassed = False
        try:
            payload, detections = await asyncio.wait_for(
                asyncio.to_thread(anonymize_body, app.state.detector, vault, body),
                timeout=settings.detection_timeout,
            )
        except Exception as exc:
            if settings.strict:
                return JSONResponse(
                    status_code=503,
                    content={
                        "error": {
                            "type": "piihole_detection_error",
                            "message": f"PII detection failed: {exc!r}",
                        }
                    },
                )
            await audit.record_failure(request_id, repr(exc))
            payload, detections, bypassed = body, [], True
        for d in detections:
            await audit.record(
                request_id, d.entity_type, d.value, d.token, d.lang, "request"
            )
        extra_headers = {"X-Piihole-Bypassed": "true"} if bypassed else {}
        upstream = await app.state.client.post(
            "/v1/messages", json=payload, headers=forward_headers(request)
        )
        data = upstream.json()
        if upstream.status_code == 200:
            data = transform_response(data, vault.detokenize)
        return JSONResponse(
            status_code=upstream.status_code, content=data, headers=extra_headers
        )
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `pytest tests/test_proxy_messages.py -v`
Expected: 5 passed.

- [ ] **Step 5: Run the full suite and commit**

Run: `pytest -v`
Expected: all pass.

```bash
git add src/piihole/proxy.py tests/test_proxy_messages.py
git commit -m "feat: anonymized /v1/messages with audit and fail-open/strict modes"
```

---

### Task 9: /v1/messages streaming (SSE detokenization)

**Files:**
- Modify: `src/piihole/proxy.py`
- Test: `tests/test_proxy_streaming.py`

**Interfaces:**
- Consumes: `StreamDetokenizer` (Task 3), `anonymize_body` (Task 8).
- Produces: streaming branch in the `/v1/messages` route (when body has `"stream": true`) and module function `transform_sse_line(line: str, detok: StreamDetokenizer) -> str`.

- [ ] **Step 1: Write the failing tests**

`tests/test_proxy_streaming.py`:

```python
import json

import httpx
import respx
from fastapi.testclient import TestClient

from piihole.proxy import create_app

from .conftest import FakeDetector

UPSTREAM = "https://api.anthropic.com/v1/messages"


def sse(events: list[tuple[str, dict]]) -> bytes:
    out = ""
    for name, payload in events:
        out += f"event: {name}\ndata: {json.dumps(payload)}\n\n"
    return out.encode()


def delta(text: str, index: int = 0) -> tuple[str, dict]:
    return (
        "content_block_delta",
        {
            "type": "content_block_delta",
            "index": index,
            "delta": {"type": "text_delta", "text": text},
        },
    )


STREAM_BODY = sse(
    [
        ("message_start", {"type": "message_start", "message": {"id": "msg_1"}}),
        ("content_block_start", {"type": "content_block_start", "index": 0}),
        delta("Réponse pour [EM"),
        delta("AIL_1] et [PERSON_1]"),
        ("content_block_stop", {"type": "content_block_stop", "index": 0}),
        ("message_stop", {"type": "message_stop"}),
    ]
)


def collect_text_deltas(raw: str) -> str:
    text = ""
    for line in raw.splitlines():
        if not line.startswith("data: "):
            continue
        payload = json.loads(line[6:])
        if payload.get("type") == "content_block_delta":
            text += payload["delta"]["text"]
    return text


@respx.mock
def test_streaming_detokenizes_across_chunks(app_settings):
    respx.post(UPSTREAM).mock(
        return_value=httpx.Response(
            200,
            content=STREAM_BODY,
            headers={"content-type": "text/event-stream"},
        )
    )
    app = create_app(app_settings, detector=FakeDetector())
    with TestClient(app) as client:
        client.post(
            "/v1/messages",
            json={
                "model": "claude-sonnet-5",
                "messages": [
                    {
                        "role": "user",
                        "content": "Écris à jean.dupont@example.com pour Jean Dupont",
                    }
                ],
            },
        )
        resp = client.post(
            "/v1/messages",
            json={
                "model": "claude-sonnet-5",
                "stream": True,
                "messages": [{"role": "user", "content": "continue"}],
            },
        )
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/event-stream")
    assert collect_text_deltas(resp.text) == (
        "Réponse pour jean.dupont@example.com et Jean Dupont"
    )


@respx.mock
def test_streaming_flushes_pending_before_block_stop(app_settings):
    body = sse(
        [
            delta("fin [PERS"),
            ("content_block_stop", {"type": "content_block_stop", "index": 0}),
        ]
    )
    respx.post(UPSTREAM).mock(
        return_value=httpx.Response(
            200, content=body, headers={"content-type": "text/event-stream"}
        )
    )
    app = create_app(app_settings, detector=FakeDetector())
    with TestClient(app) as client:
        resp = client.post(
            "/v1/messages",
            json={
                "model": "claude-sonnet-5",
                "stream": True,
                "messages": [{"role": "user", "content": "x"}],
            },
        )
    assert collect_text_deltas(resp.text) == "fin [PERS"
    assert "content_block_stop" in resp.text
```

Note: the first non-streaming call in the first test populates the vault (FakeDetector tokenizes the email and the name), so the streaming response tokens `[EMAIL_1]`/`[PERSON_1]` resolve.

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest tests/test_proxy_streaming.py -v`
Expected: FAIL — the current route calls `upstream.json()` on an SSE body (json.JSONDecodeError) or returns the tokens unresolved.

- [ ] **Step 3: Implement the streaming branch**

In `src/piihole/proxy.py`, add imports:

```python
from fastapi.responses import JSONResponse, StreamingResponse

from .stream import StreamDetokenizer
```

Add the module function:

```python
def transform_sse_line(line: str, detok: StreamDetokenizer) -> str:
    if not line.startswith("data: "):
        return line + "\n"
    try:
        payload = json.loads(line[6:])
    except json.JSONDecodeError:
        return line + "\n"
    prefix = ""
    if (
        payload.get("type") == "content_block_delta"
        and payload.get("delta", {}).get("type") == "text_delta"
    ):
        payload["delta"]["text"] = detok.feed(payload["delta"]["text"])
    elif payload.get("type") == "content_block_stop":
        rest = detok.flush()
        if rest:
            synthetic = {
                "type": "content_block_delta",
                "index": payload.get("index", 0),
                "delta": {"type": "text_delta", "text": rest},
            }
            prefix = (
                "event: content_block_delta\ndata: "
                + json.dumps(synthetic)
                + "\n\n"
            )
    return prefix + "data: " + json.dumps(payload) + "\n"
```

(also add `import json` to the imports.)

In the `messages` route, replace the upstream call block (everything after `extra_headers = ...`) with:

```python
        if payload.get("stream") is True:
            req = app.state.client.build_request(
                "POST", "/v1/messages", json=payload, headers=forward_headers(request)
            )
            upstream = await app.state.client.send(req, stream=True)
            if upstream.status_code != 200:
                content = await upstream.aread()
                await upstream.aclose()
                return Response(
                    content=content,
                    status_code=upstream.status_code,
                    media_type=upstream.headers.get("content-type"),
                    headers=extra_headers,
                )
            detok = StreamDetokenizer(vault)

            async def stream():
                try:
                    async for line in upstream.aiter_lines():
                        yield transform_sse_line(line, detok)
                finally:
                    await upstream.aclose()

            return StreamingResponse(
                stream(),
                status_code=200,
                media_type=upstream.headers.get("content-type", "text/event-stream"),
                headers=extra_headers,
            )
        upstream = await app.state.client.post(
            "/v1/messages", json=payload, headers=forward_headers(request)
        )
        data = upstream.json()
        if upstream.status_code == 200:
            data = transform_response(data, vault.detokenize)
        return JSONResponse(
            status_code=upstream.status_code, content=data, headers=extra_headers
        )
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `pytest tests/test_proxy_streaming.py -v`
Expected: 2 passed.

- [ ] **Step 5: Run the full suite and commit**

Run: `pytest -v`
Expected: all pass.

```bash
git add src/piihole/proxy.py tests/test_proxy_streaming.py
git commit -m "feat: sse streaming detokenization on /v1/messages"
```

---

### Task 10: Dashboard (query log UI + JSON APIs)

**Files:**
- Create: `src/piihole/dashboard/index.html`
- Modify: `src/piihole/proxy.py`
- Test: `tests/test_dashboard.py`

**Interfaces:**
- Consumes: `AuditLog.stats()`, `AuditLog.recent()` (Task 4).
- Produces: `GET /dashboard` (HTML), `GET /api/stats` (JSON from `audit.stats()`), `GET /api/events?limit=&offset=` (JSON list from `audit.recent()`). All registered BEFORE the catch-all.

- [ ] **Step 1: Write the failing tests**

`tests/test_dashboard.py`:

```python
import httpx
import respx
from fastapi.testclient import TestClient

from piihole.proxy import create_app

from .conftest import FakeDetector

UPSTREAM = "https://api.anthropic.com/v1/messages"


@respx.mock
def test_stats_and_events_after_a_request(app_settings):
    respx.post(UPSTREAM).mock(
        return_value=httpx.Response(
            200,
            json={"id": "m", "type": "message", "content": [{"type": "text", "text": "ok"}]},
        )
    )
    app = create_app(app_settings, detector=FakeDetector())
    with TestClient(app) as client:
        client.post(
            "/v1/messages",
            json={
                "model": "claude-sonnet-5",
                "messages": [
                    {"role": "user", "content": "mail: jean.dupont@example.com"}
                ],
            },
        )
        stats = client.get("/api/stats").json()
        events = client.get("/api/events", params={"limit": 10}).json()
    assert stats["total_events"] == 1
    assert stats["by_type"]["EMAIL_ADDRESS"] == 1
    assert events[0]["token"] == "[EMAIL_1]"


@respx.mock
def test_dashboard_serves_html(app_settings):
    app = create_app(app_settings, detector=FakeDetector())
    with TestClient(app) as client:
        resp = client.get("/dashboard")
    assert resp.status_code == 200
    assert "text/html" in resp.headers["content-type"]
    assert "pii-hole" in resp.text
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest tests/test_dashboard.py -v`
Expected: FAIL — `/api/stats` falls through to the pass-through (respx raises on the unmocked upstream GET, or a non-dict body), `/dashboard` likewise.

- [ ] **Step 3: Implement routes and page**

In `src/piihole/proxy.py`, add imports:

```python
from pathlib import Path

from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
```

Add module constant:

```python
DASHBOARD_DIR = Path(__file__).parent / "dashboard"
```

Inside `create_app`, register BEFORE the catch-all:

```python
    @app.get("/dashboard")
    async def dashboard():
        return FileResponse(DASHBOARD_DIR / "index.html")

    @app.get("/api/stats")
    async def api_stats():
        return await audit.stats()

    @app.get("/api/events")
    async def api_events(limit: int = 50, offset: int = 0):
        return await audit.recent(limit=min(limit, 200), offset=offset)
```

`src/piihole/dashboard/index.html`:

```html
<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>pii-hole</title>
<style>
:root { --bg:#0b1120; --card:#151d31; --text:#e2e8f0; --muted:#94a3b8; --accent:#38bdf8; --danger:#f87171; }
* { box-sizing:border-box; margin:0; }
body { background:var(--bg); color:var(--text); font:15px/1.5 system-ui,sans-serif; padding:2rem; }
h1 { font-size:1.4rem; margin-bottom:1.5rem; }
h1 span { color:var(--accent); }
.cards { display:flex; gap:1rem; flex-wrap:wrap; margin-bottom:2rem; }
.card { background:var(--card); border-radius:8px; padding:1rem 1.5rem; min-width:140px; }
.card .num { font-size:1.8rem; font-weight:700; }
.card .label { color:var(--muted); font-size:.85rem; }
.card.failures .num { color:var(--danger); }
table { width:100%; border-collapse:collapse; background:var(--card); border-radius:8px; overflow:hidden; }
th, td { text-align:left; padding:.5rem .9rem; font-size:.85rem; }
th { color:var(--muted); font-weight:600; border-bottom:1px solid #2b3654; }
tr:nth-child(even) td { background:rgba(255,255,255,.02); }
td.type { color:var(--accent); font-family:monospace; }
td.type.failure { color:var(--danger); }
td.value, td.token { font-family:monospace; word-break:break-all; }
</style>
</head>
<body>
<h1><span>pii-hole</span> — query log</h1>
<div class="cards" id="cards"></div>
<table>
<thead><tr><th>Time</th><th>Type</th><th>Value</th><th>Token</th><th>Lang</th></tr></thead>
<tbody id="rows"></tbody>
</table>
<script>
async function refresh() {
  const [stats, events] = await Promise.all([
    fetch('/api/stats').then(r => r.json()),
    fetch('/api/events?limit=100').then(r => r.json()),
  ]);
  const cards = [
    {label: 'total masked', num: stats.total_events - stats.failures},
    {label: 'detection failures', num: stats.failures, cls: 'failures'},
  ];
  for (const [type, n] of Object.entries(stats.by_type)) {
    if (type !== 'DETECTION_FAILURE') cards.push({label: type, num: n});
  }
  document.getElementById('cards').innerHTML = cards.map(c =>
    `<div class="card ${c.cls || ''}"><div class="num">${c.num}</div><div class="label">${c.label}</div></div>`
  ).join('');
  document.getElementById('rows').innerHTML = events.map(e => {
    const failure = e.entity_type === 'DETECTION_FAILURE';
    return `<tr><td>${e.ts.slice(0, 19).replace('T', ' ')}</td>
      <td class="type ${failure ? 'failure' : ''}">${e.entity_type}</td>
      <td class="value">${escapeHtml(e.value || '')}</td>
      <td class="token">${e.token || ''}</td><td>${e.lang || ''}</td></tr>`;
  }).join('');
}
function escapeHtml(s) {
  return s.replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
}
refresh();
setInterval(refresh, 5000);
</script>
</body>
</html>
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `pytest tests/test_dashboard.py -v`
Expected: 2 passed.

- [ ] **Step 5: Run the full suite and commit**

Run: `pytest -v`
Expected: all pass.

```bash
git add src/piihole/proxy.py src/piihole/dashboard tests/test_dashboard.py
git commit -m "feat: query-log dashboard and stats/events apis"
```

---

### Task 11: CLI, Docker and compose

**Files:**
- Create: `src/piihole/cli.py`, `Dockerfile`, `docker-compose.yml`, `.dockerignore`
- Test: `tests/test_cli.py`

**Interfaces:**
- Consumes: `Settings.from_env()`, `create_app`.
- Produces: console script `piihole` with subcommand `serve` (entry point declared in Task 1's pyproject). Docker image listening on 0.0.0.0:8055 inside the container, audit DB in the `/data` volume.

- [ ] **Step 1: Write the failing test**

`tests/test_cli.py`:

```python
from unittest.mock import patch

from piihole.cli import main


def test_serve_invokes_uvicorn(monkeypatch):
    monkeypatch.setenv("PIIHOLE_PORT", "9123")
    with patch("piihole.cli.uvicorn.run") as run, patch(
        "piihole.cli.create_app"
    ) as factory:
        main(["serve"])
    factory.assert_called_once()
    assert run.call_args.kwargs["port"] == 9123
    assert run.call_args.kwargs["host"] == "127.0.0.1"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_cli.py -v`
Expected: FAIL (ModuleNotFoundError: piihole.cli).

- [ ] **Step 3: Implement the CLI**

`src/piihole/cli.py`:

```python
from __future__ import annotations

import argparse

import uvicorn

from .config import Settings
from .proxy import create_app


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="piihole")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("serve", help="start the anonymization proxy")
    args = parser.parse_args(argv)
    if args.command == "serve":
        settings = Settings.from_env()
        uvicorn.run(create_app(settings), host=settings.host, port=settings.port)
```

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_cli.py -v`
Expected: 1 passed.

- [ ] **Step 5: Write Docker files**

`Dockerfile`:

```dockerfile
FROM python:3.12-slim

WORKDIR /app
COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install --no-cache-dir . \
    && python -m spacy download fr_core_news_lg \
    && python -m spacy download en_core_web_lg

ENV PIIHOLE_HOST=0.0.0.0 \
    PIIHOLE_DB_PATH=/data/piihole.db

VOLUME /data
EXPOSE 8055
CMD ["piihole", "serve"]
```

`.dockerignore`:

```
.git
.venv
venv
__pycache__
*.db
dist
docs
tests
.pytest_cache
```

`docker-compose.yml`:

```yaml
services:
  piihole:
    build: .
    image: ghcr.io/jeremiesamson/pii-hole:latest
    ports:
      - "127.0.0.1:8055:8055"
    volumes:
      - piihole-data:/data
    restart: unless-stopped

volumes:
  piihole-data:
```

- [ ] **Step 6: Build the image and smoke-test it**

Run: `docker build -t piihole /home/jerem/claude-scripts/pii-hole` (long: downloads both lg models).
Then: `docker run -d --rm --name piihole-smoke -p 127.0.0.1:8056:8055 piihole && sleep 30 && curl -s http://127.0.0.1:8056/health && docker stop piihole-smoke`
Expected: `{"status":"ok","detector_ready":true}`.

- [ ] **Step 7: Commit**

```bash
git add src/piihole/cli.py tests/test_cli.py Dockerfile .dockerignore docker-compose.yml
git commit -m "feat: cli entrypoint and docker packaging"
```

---

### Task 12: CI (GitHub Actions: tests + GHCR publish on tag)

**Files:**
- Create: `.github/workflows/ci.yml`

**Interfaces:**
- Consumes: the full repo. CI tests run with the `md` spaCy models through `PIIHOLE_MODEL_FR`/`PIIHOLE_MODEL_EN` (smaller download; the Settings override from Task 1 makes this work). PyPI publishing is phase 2, not here.
- Produces: green `tests` job on every push/PR to master; `publish` job pushes `ghcr.io/jeremiesamson/pii-hole:{latest,vX.Y.Z}` on `v*` tags.

- [ ] **Step 1: Write the workflow**

`.github/workflows/ci.yml`:

```yaml
name: CI

on:
  push:
    branches: [master]
    tags: ["v*"]
  pull_request:

jobs:
  tests:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-python@v5
        with:
          python-version: "3.12"
          cache: pip
      - run: pip install -e ".[dev]"
      - run: |
          python -m spacy download fr_core_news_md
          python -m spacy download en_core_web_md
      - run: pytest -v
        env:
          PIIHOLE_MODEL_FR: fr_core_news_md
          PIIHOLE_MODEL_EN: en_core_web_md

  publish:
    if: startsWith(github.ref, 'refs/tags/v')
    needs: tests
    runs-on: ubuntu-latest
    permissions:
      contents: read
      packages: write
    steps:
      - uses: actions/checkout@v4
      - uses: docker/login-action@v3
        with:
          registry: ghcr.io
          username: ${{ github.actor }}
          password: ${{ secrets.GITHUB_TOKEN }}
      - uses: docker/build-push-action@v6
        with:
          context: .
          push: true
          tags: |
            ghcr.io/jeremiesamson/pii-hole:latest
            ghcr.io/jeremiesamson/pii-hole:${{ github.ref_name }}
```

- [ ] **Step 2: Validate the workflow syntax locally**

Run: `python -c "import yaml, pathlib; yaml.safe_load(pathlib.Path('/home/jerem/claude-scripts/pii-hole/.github/workflows/ci.yml').read_text()); print('OK')"`
Expected: `OK` (pyyaml is available transitively; if not, `pip install pyyaml` first).

- [ ] **Step 3: Run the full suite one last time**

Run: `pytest -v`
Expected: all tests pass.

- [ ] **Step 4: Commit**

```bash
git add .github/workflows/ci.yml
git commit -m "ci: tests and ghcr publish on tag"
```

---

## Out of scope for this plan (per spec)

- Claude Code plugin (`plugin/`, marketplace.json) — phase 2.
- PyPI publishing workflow — phase 2.
- Final README with demo GIF — phase 2.
- GitHub repo creation and push — done manually after the MVP passes (never push without confirmation).
