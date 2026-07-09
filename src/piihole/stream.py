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
