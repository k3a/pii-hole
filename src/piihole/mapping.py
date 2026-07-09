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
