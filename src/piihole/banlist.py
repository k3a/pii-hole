from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from pathlib import Path

import regex

logger = logging.getLogger("piihole")


@dataclass(frozen=True)
class BanRule:
    """One banlist regex and where it was written (`path:line`)."""

    pattern: str
    source: str

# Same engine and flags Presidio compiles patterns with, so a line that loads
# here is guaranteed to compile there.
FLAGS = regex.IGNORECASE | regex.MULTILINE

# A file name becomes both the entity type and the token label ("[TYPE_1]").
# The length cap bounds how much of a split token the stream detokenizer holds
# back (see stream.MAX_TOKEN_LEN).
MAX_TYPE_LEN = 32
TYPE_RE = re.compile(r"[A-Z][A-Z0-9_]*")


def load_banlist(path: str) -> dict[str, list[BanRule]]:
    """Read `<path>/<TYPE>.txt` files into {entity type: [BanRule, ...]}.

    One case-insensitive regex per line; blank lines and lines starting with
    `#` are skipped. Each rule remembers its `file:line` so the query log can
    say which line matched. Anything invalid raises ValueError naming the file
    and line: a banlist silently ignored is a leak, so startup fails instead.
    """
    directory = Path(path).expanduser()
    if not directory.is_dir():
        logger.info("banlist: no directory at %s, no custom rules loaded", directory)
        return {}
    banned: dict[str, list[str]] = {}
    for file in sorted(directory.glob("*.txt")):
        entity_type = file.stem.upper()
        if len(entity_type) > MAX_TYPE_LEN or TYPE_RE.fullmatch(entity_type) is None:
            raise ValueError(
                f"{file}: file name must be a type like PERSON or CUSTOMER_ID "
                f"(A-Z, 0-9, _; at most {MAX_TYPE_LEN} chars)"
            )
        count = 0
        for number, line in enumerate(
            file.read_text(encoding="utf-8").splitlines(), start=1
        ):
            pattern = line.strip()
            if not pattern or pattern.startswith("#"):
                continue
            try:
                compiled = regex.compile(pattern, FLAGS)
            except regex.error as exc:
                raise ValueError(f"{file}:{number}: invalid regex {pattern!r}: {exc}")
            if compiled.search(""):
                raise ValueError(
                    f"{file}:{number}: regex {pattern!r} matches the empty string"
                )
            banned.setdefault(entity_type, []).append(
                BanRule(pattern, f"{file.name}:{number}")
            )
            count += 1
        logger.info("banlist: loaded %s (%d rules) as %s", file, count, entity_type)
    total = sum(len(rules) for rules in banned.values())
    logger.info("banlist: %d rules loaded from %d files in %s", total, len(banned), directory)
    return banned
