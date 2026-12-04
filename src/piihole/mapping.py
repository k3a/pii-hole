from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Callable
from threading import Lock

OnRestore = Callable[[str, str], None]

ENTITY_LABELS: dict[str, str] = {
    "PERSON": "PERSON",
    "EMAIL_ADDRESS": "EMAIL",
    "PHONE_NUMBER": "PHONE",
    "IP_ADDRESS": "IP",
    "IBAN_CODE": "IBAN",
    "CREDIT_CARD": "CARD",
    "SECRET": "SECRET",
}

# Types from the user banlist have no entry above and use their own name as the
# label, so a token is any "[LABEL_N]". Restoring only touches tokens the vault
# actually issued, so a stray "[FOO_1]" in a response is left alone.
TOKEN_RE = re.compile(r"\[[A-Z][A-Z0-9_]*_\d+\]")


class TokenVault:
    def __init__(self) -> None:
        self._by_value: dict[str, str] = {}
        self._by_token: dict[str, str] = {}
        self._entity_by_token: dict[str, str] = {}
        self._counters: dict[str, int] = defaultdict(int)
        self._dirty: set[str] = set()
        self._lock = Lock()

    def tokenize(self, value: str, entity_type: str) -> str:
        label = ENTITY_LABELS.get(entity_type, entity_type)
        with self._lock:
            token = self._by_value.get(value)
            if token is None:
                self._counters[label] += 1
                token = f"[{label}_{self._counters[label]}]"
                self._by_value[value] = token
                self._by_token[token] = value
                self._entity_by_token[token] = entity_type
            self._dirty.add(token)
            return token

    def load(self, rows: list[tuple[str, str, str]]) -> None:
        """Restore persisted (token, value, entity_type) rows.

        Counters resume after the highest persisted number per label so new
        tokens never collide with restored ones.
        """
        with self._lock:
            for token, value, entity_type in rows:
                if TOKEN_RE.fullmatch(token) is None:
                    continue
                label, _, number = token[1:-1].rpartition("_")
                self._by_value[value] = token
                self._by_token[token] = value
                self._entity_by_token[token] = entity_type
                self._counters[label] = max(self._counters[label], int(number))

    def drain_dirty(self) -> list[tuple[str, str, str]]:
        """Return (token, value, entity_type) for tokens created or reused
        since the last drain, so the caller can persist / refresh them."""
        with self._lock:
            tokens, self._dirty = self._dirty, set()
            return [
                (t, self._by_token[t], self._entity_by_token[t])
                for t in tokens
                if t in self._by_token
            ]

    def forget(self, tokens: list[str]) -> None:
        """Drop tokens from memory (counters are kept, numbers are not reused)."""
        with self._lock:
            for token in tokens:
                value = self._by_token.pop(token, None)
                if value is not None:
                    self._by_value.pop(value, None)
                self._entity_by_token.pop(token, None)
                self._dirty.discard(token)

    def resolve(self, token: str) -> str | None:
        return self._by_token.get(token)

    def entity_type(self, token: str) -> str | None:
        return self._entity_by_token.get(token)

    def detokenize(self, text: str, on_restore: OnRestore | None = None) -> str:
        def replace(match: re.Match[str]) -> str:
            token = match.group(0)
            value = self._by_token.get(token)
            if value is None:
                return token
            if on_restore is not None:
                on_restore(token, value)
            return value

        return TOKEN_RE.sub(replace, text)
