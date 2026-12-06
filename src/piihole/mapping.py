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
        self._rule_by_token: dict[str, str | None] = {}
        self._counters: dict[str, int] = defaultdict(int)
        self._lock = Lock()

    def tokenize(
        self, value: str, entity_type: str, rule: str | None = None
    ) -> str:
        label = ENTITY_LABELS.get(entity_type, entity_type)
        with self._lock:
            token = self._by_value.get(value)
            if token is None:
                self._counters[label] += 1
                token = f"[{label}_{self._counters[label]}]"
                self._by_value[value] = token
                self._by_token[token] = value
                self._entity_by_token[token] = entity_type
                self._rule_by_token[token] = rule
            return token

    def resolve(self, token: str) -> str | None:
        return self._by_token.get(token)

    def entity_type(self, token: str) -> str | None:
        return self._entity_by_token.get(token)

    def rule(self, token: str) -> str | None:
        return self._rule_by_token.get(token)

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
