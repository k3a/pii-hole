from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass

import regex

from .config import Settings

# Opt-in detector for `key = value` secrets in config-like text (YAML, JSON,
# XML, TOML, ini, .env, shell, source code). Only the value is matched, so the
# key stays readable to the model and just the secret becomes a token.

# A key counts when its identifier *ends* with one of these words, so
# `DB_PASSWORD`, `githubToken` and `aws.secret_access_key` match while
# `max_tokens`, `tokenizer` and `password_file` do not.
SENSITIVE_WORDS = (
    r"pass(?:word|wd|phrase)?|pwd|secret(?:[_-]?key)?|token|"
    r"api[_-]?key|access[_-]?key|private[_-]?key|credentials?"
)
KEY = rf"(?<!\w)[\w.-]*?(?:{SENSITIVE_WORDS})(?![\w])"

_QUOTED = r"""(?:"(?P<dq>(?:[^"\\\n]|\\.)*)"|'(?P<sq>(?:[^'\\\n]|\\.)*)')"""
# Unquoted values stop at whitespace, quotes and angle brackets; trailing
# punctuation is trimmed afterwards (see _trim_bare).
_BARE = r"""(?P<bare>[^\s"'<>]+)"""
VALUE = rf"(?:{_QUOTED}|{_BARE})"

# `=>` (php, ruby), `=` and `:`, but not `==`, `::` or `://`.
SEP = r"(?:=>|=(?!=)|:(?![:/]))"

# (rule name, pattern); earlier rules win when two start at the same place.
PATTERNS: list[tuple[str, str]] = [
    # password: str = "x"   (annotated assignment)
    (
        "kv-typed-assignment",
        rf"""{KEY}["']?[ \t]*:[ \t]*[A-Za-z_][\w.\[\], |]*?[ \t]*=(?!=)[ \t]*{VALUE}""",
    ),
    # password=x, "password": "x", export TOKEN='x', 'password' => 'x'
    ("kv-assignment", rf"""{KEY}["']?[ \t]*{SEP}[ \t]*{VALUE}"""),
    # <password>x</password>
    (
        "kv-xml-element",
        rf"""<(?:{KEY})(?:\s[^>]*)?>\s*(?P<bare>[^<\s][^<]*?)\s*</""",
    ),
    # <add key="password" value="x"/>
    (
        "kv-xml-attribute",
        rf"""\b(?:key|name)\s*=\s*(["'])[\w.-]*?(?:{SENSITIVE_WORDS})\1"""
        rf"""\s+value\s*=\s*{_QUOTED}""",
    ),
]

_COMPILED = [
    (name, regex.compile(pattern, regex.IGNORECASE | regex.MULTILINE))
    for name, pattern in PATTERNS
]

# Values that are not secrets: references, templates, masks and filler.
_PLACEHOLDER_WORDS = frozenset(
    "changeme change_me change-me changeit placeholder example sample dummy "
    "null none nil undefined true false yes no todo tbd fixme redacted hidden "
    "secret password passwd pwd token apikey api_key api-key n/a na".split()
)
_PLACEHOLDER_RES = [
    re.compile(pattern, re.IGNORECASE)
    for pattern in (
        r"\$[{(]?[\w:.\-]*[})]?",  # $VAR ${VAR} $(cmd)
        r"\{\{.*\}\}",  # {{ template }}
        r"<[^>]*>",  # <your-key>
        r"%\(.*\)s|%\w+%",  # %(name)s %VAR%
        r"[*xX#._\-]+",  # ****  xxxx  ....
        r"(?:your|my)[\w\- ]*",  # your_api_key
        r".*_here",  # paste_it_here
        r".*[(\[{]",  # os.getenv(  environ[  — a call, not a literal
    )
]
# Tokens this proxy already produced must never be masked again.
_TOKEN_RE = re.compile(r"\[[A-Z][A-Z0-9_]*_\d+\]")


@dataclass(frozen=True)
class KeyValueMatch:
    start: int
    end: int
    rule: str


def is_placeholder(value: str) -> bool:
    stripped = value.strip()
    if stripped.casefold() in _PLACEHOLDER_WORDS:
        return True
    return any(p.fullmatch(stripped) for p in _PLACEHOLDER_RES)


_CLOSERS = {")": "(", "]": "[", "}": "{"}


def _trim_bare(value: str) -> str:
    """Drop trailing `,` `;` and closers that have no opener inside the value.

    `pw=abc);` -> `abc`, but `${PW}` and `[TOKEN_3]` keep their brackets.
    """
    while value:
        last = value[-1]
        if last in ",;" or (
            last in _CLOSERS and value.count(last) > value.count(_CLOSERS[last])
        ):
            value = value[:-1]
        else:
            break
    return value


def shannon_entropy(value: str) -> float:
    """Bits per character."""
    if not value:
        return 0.0
    total = len(value)
    return -sum(n / total * math.log2(n / total) for n in Counter(value).values())


class KeyValueDetector:
    def __init__(
        self,
        min_length: int = 0,
        min_entropy: float = 0.0,
        mask_placeholders: bool = False,
    ) -> None:
        self._min_length = min_length
        self._min_entropy = min_entropy
        self._mask_placeholders = mask_placeholders

    @classmethod
    def from_settings(cls, settings: Settings) -> KeyValueDetector | None:
        if not settings.keyvalue_secrets:
            return None
        return cls(
            settings.keyvalue_min_length,
            settings.keyvalue_min_entropy,
            settings.keyvalue_mask_placeholders,
        )

    def _accept(self, value: str) -> bool:
        if not value.strip() or _TOKEN_RE.fullmatch(value.strip()):
            return False
        if not self._mask_placeholders and is_placeholder(value):
            return False
        if len(value) < self._min_length:
            return False
        return shannon_entropy(value) >= self._min_entropy

    def find(self, text: str, timeout: float | None = None) -> list[KeyValueMatch]:
        matches: list[KeyValueMatch] = []
        covered: list[tuple[int, int]] = []
        for name, pattern in _COMPILED:
            for m in pattern.finditer(text, timeout=timeout):
                # A higher-priority rule already consumed this key.
                if any(start <= m.start() < end for start, end in covered):
                    continue
                group = next(
                    (
                        g
                        for g in ("dq", "sq", "bare")
                        if g in pattern.groupindex and m.group(g) is not None
                    ),
                    None,
                )
                if group is None:
                    continue
                value = m.group(group)
                start, end = m.span(group)
                if group == "bare":
                    value = _trim_bare(value)
                    end = start + len(value)
                if not self._accept(value):
                    continue
                covered.append((m.start(), m.end()))
                matches.append(KeyValueMatch(start, end, name))
        return matches
