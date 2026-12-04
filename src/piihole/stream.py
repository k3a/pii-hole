from __future__ import annotations

import json
import re

from .mapping import TOKEN_RE, OnRestore, TokenVault

# "[" + a label of at most banlist.MAX_TYPE_LEN chars + "_" + digits + "]".
MAX_TOKEN_LEN = 48
_PARTIAL_RE = re.compile(r"\[(?:[A-Z][A-Z0-9_]*)?$")


class JsonFragmentVault:
    def __init__(self, vault: TokenVault) -> None:
        self._vault = vault

    def detokenize(self, text: str, on_restore: OnRestore | None = None) -> str:
        def replace(match: re.Match[str]) -> str:
            token = match.group(0)
            value = self._vault.resolve(token)
            if value is None:
                return token
            if on_restore is not None:
                on_restore(token, value)
            return json.dumps(value)[1:-1]

        return TOKEN_RE.sub(replace, text)


class StreamDetokenizer:
    def __init__(
        self,
        vault: TokenVault | JsonFragmentVault,
        on_restore: OnRestore | None = None,
    ) -> None:
        self._vault = vault
        self._on_restore = on_restore
        self._pending = ""

    def feed(self, text: str) -> str:
        buf = self._vault.detokenize(self._pending + text, self._on_restore)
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
