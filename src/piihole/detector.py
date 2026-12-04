from __future__ import annotations

import time
from bisect import bisect_left, insort
from collections import defaultdict
from dataclasses import dataclass

import regex
from presidio_analyzer import Pattern, PatternRecognizer, RecognizerResult
from presidio_analyzer.predefined_recognizers import (
    CreditCardRecognizer,
    EmailRecognizer,
    IbanRecognizer,
    IpRecognizer,
    PhoneRecognizer,
)

from .allowlist import load_allowlist
from .banlist import FLAGS, load_banlist
from .config import Settings
from .mapping import TokenVault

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

# The proxy is long-running, so the span cache needs a ceiling: without one every
# distinct text analysed stays resident for the lifetime of the process.
SPAN_CACHE_MAX = 512

# Banlist matches are explicit, so no built-in pattern can outscore them when
# spans overlap (see _merge_overlaps; on a tie the longer span wins).
BANLIST_SCORE = 1.0


def keep_span(entity_type: str, value: str, allowlist: frozenset[str]) -> bool:
    return entity_type == "SECRET" or value.strip().casefold() not in allowlist


@dataclass(frozen=True)
class Detection:
    value: str
    token: str
    entity_type: str
    # Kept for the audit table, whose `lang` column predates language-agnostic
    # detection; new events leave it empty.
    lang: str | None = None


@dataclass(frozen=True)
class MergedSpan:
    start: int
    end: int
    entity_type: str


class Detector:
    """Regex- and checksum-based PII detection, with no NLP models.

    Names are never guessed: PERSON only exists through banlist/PERSON.txt.
    Presidio's pattern recognizers are called directly (no AnalyzerEngine), so
    nothing tokenizes, lemmatizes or runs NER on the text.
    """

    def __init__(self, settings: Settings) -> None:
        self._recognizers = [
            EmailRecognizer(),
            PhoneRecognizer(),
            CreditCardRecognizer(),
            IpRecognizer(),
            IbanRecognizer(),
            PatternRecognizer(supported_entity="SECRET", patterns=SECRET_PATTERNS),
        ]
        # One compiled regex per line, not one big alternation: the regex
        # module rejects each pattern on its literal prefix almost for free,
        # while a combined `a|b|...` is tried at every position (measured ~25x
        # slower on 200 patterns) and would hide overlapping matches.
        self._banlist = [
            (entity_type, [regex.compile(expr, FLAGS) for expr in expressions])
            for entity_type, expressions in load_banlist(settings.banlist_path).items()
        ]
        self._regex_timeout = settings.detection_timeout
        self._allowlist = load_allowlist(settings.allowlist_path)
        self._span_cache: dict[str, list[MergedSpan]] = {}
        self._span_cache_max = SPAN_CACHE_MAX

    def anonymize(self, text: str, vault: TokenVault) -> tuple[str, list[Detection]]:
        spans = self._span_cache.get(text)
        if spans is None:
            spans = self._detect(text)
            self._span_cache[text] = spans
            while len(self._span_cache) > self._span_cache_max:
                self._span_cache.pop(next(iter(self._span_cache)))
        detections: list[Detection] = []
        pieces: list[str] = []
        cursor = 0
        for span in spans:
            value = text[span.start : span.end]
            token = vault.tokenize(value, span.entity_type)
            pieces.append(text[cursor : span.start])
            pieces.append(token)
            cursor = span.end
            detections.append(Detection(value, token, span.entity_type))
        pieces.append(text[cursor:])
        return "".join(pieces), detections

    def _detect(self, text: str) -> list[MergedSpan]:
        results: list[RecognizerResult] = []
        for recognizer in self._recognizers:
            results.extend(recognizer.analyze(text, recognizer.supported_entities))
        results.extend(self._banlist_matches(text))
        return [
            span
            for span in self._merge_overlaps(results)
            if keep_span(span.entity_type, text[span.start : span.end], self._allowlist)
        ]

    def _banlist_matches(self, text: str) -> list[RecognizerResult]:
        # The timeout is a deadline shared by every pattern. A runaway regex
        # raises instead of spinning: asyncio cannot cancel a worker thread, so
        # without it the thread would outlive the request that timed out.
        deadline = time.monotonic() + self._regex_timeout
        results = []
        for entity_type, patterns in self._banlist:
            for pattern in patterns:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError("banlist matching exceeded its time budget")
                for match in pattern.finditer(text, timeout=remaining):
                    if match.end() > match.start():
                        results.append(
                            RecognizerResult(
                                entity_type, match.start(), match.end(), BANLIST_SCORE
                            )
                        )
        return results

    @staticmethod
    def _merge_overlaps(results: list[RecognizerResult]) -> list[MergedSpan]:
        by_type: dict[str, list[RecognizerResult]] = defaultdict(list)
        for result in results:
            by_type[result.entity_type].append(result)

        # Within one entity type, overlapping spans describe the same thing
        # matched twice (two banlist lines, say), so unioning them is what we
        # want. Across types it is not: a wide span of one type would swallow
        # the precise detections it covers and the ordinary words between them.
        unioned: list[tuple[MergedSpan, float]] = []
        for entity_type, items in by_type.items():
            groups: list[list[RecognizerResult]] = []
            group_end = 0
            for result in sorted(items, key=lambda r: r.start):
                if groups and result.start < group_end:
                    groups[-1].append(result)
                    group_end = max(group_end, result.end)
                else:
                    groups.append([result])
                    group_end = result.end
            for group in groups:
                span = MergedSpan(
                    min(r.start for r in group), max(r.end for r in group), entity_type
                )
                unioned.append((span, max(r.score for r in group)))

        # Highest confidence wins, longest breaks ties, and anything still
        # overlapping a kept span is dropped rather than absorbed. `kept` stays
        # sorted and non-overlapping, so only the two neighbours of a candidate
        # can collide with it.
        kept: list[MergedSpan] = []
        for span, _ in sorted(unioned, key=lambda item: (-item[1], item[0].start - item[0].end)):
            index = bisect_left(kept, span.start, key=lambda other: other.start)
            if index > 0 and kept[index - 1].end > span.start:
                continue
            if index < len(kept) and kept[index].start < span.end:
                continue
            insort(kept, span, key=lambda other: other.start)
        return kept
