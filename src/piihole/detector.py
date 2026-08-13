from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass

from presidio_analyzer import (
    AnalyzerEngine,
    Pattern,
    PatternRecognizer,
    RecognizerResult,
)
from presidio_analyzer.nlp_engine import NlpEngineProvider

from .allowlist import load_allowlist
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

IMPOSSIBLE_NAME_RE = re.compile(r"[|`<>={}()\[\]#*_@/\\+\n\d]")

# The proxy is long-running, so the span cache needs a ceiling: without one every
# distinct text analysed stays resident for the lifetime of the process.
SPAN_CACHE_MAX = 512

# Grammatical words that carry an initial capital at the start of a sentence and
# are the usual source of spurious PERSON spans ("Je", "The", ...). A word from
# this set never counts as evidence of a real name.
NAME_STOPWORDS = frozenset(
    {
        # français
        "je", "tu", "il", "elle", "on", "nous", "vous", "ils", "elles",
        "le", "la", "les", "un", "une", "des", "du", "de", "au", "aux",
        "ce", "cet", "cette", "ces", "ceci", "cela", "ça",
        "mon", "ton", "son", "ma", "ta", "sa", "mes", "tes", "ses",
        "notre", "votre", "leur", "leurs", "nos", "vos",
        "et", "ou", "mais", "donc", "or", "ni", "car", "si", "que", "qui",
        "quoi", "dont", "où", "quand", "comment", "pourquoi",
        "ne", "pas", "plus", "moins", "oui", "non", "toi", "moi", "lui",
        "à", "dans", "pour", "par", "sur", "sous", "avec", "sans", "chez",
        "vers", "entre", "après", "avant", "depuis", "pendant",
        # english
        "i", "you", "he", "she", "it", "we", "they",
        "the", "a", "an", "this", "that", "these", "those",
        "and", "or", "but", "so", "if", "yes", "no", "not", "nor",
        "my", "your", "his", "her", "its", "our", "their",
        "to", "in", "for", "of", "on", "at", "by", "with", "without",
        "must", "should", "would", "could", "shall", "will", "can", "may",
    }
)

# Determiners, quantifiers and discourse openers that routinely start a sentence
# with a capital. Deliberately excludes words that double as real surnames
# ("Petit", "Legrand", "Blanc", "March"), which must keep reaching the name rule.
COMMON_WORDS = frozenset(
    {
        # français
        "aucun", "aucune", "chaque", "tout", "toute", "tous", "toutes",
        "certains", "certaines", "plusieurs", "quelque", "quelques",
        "autre", "autres", "même", "mêmes", "voici", "voilà",
        "attention", "merci", "bonjour", "bonsoir", "exemple", "note",
        "ensuite", "enfin", "alors", "ainsi", "cependant", "toutefois",
        "néanmoins", "puis", "aussi", "encore", "déjà", "toujours",
        "jamais", "souvent", "parfois", "ici", "très", "trop", "beaucoup",
        "assez", "comme", "selon", "malgré", "sauf", "via", "contre",
        "lorsque", "puisque", "afin", "autant", "plutôt", "surtout",
        "environ", "presque", "seulement", "uniquement", "notamment",
        "également", "attendu", "voir", "soit",
        # english
        "each", "every", "some", "any", "all", "both", "either", "neither",
        "here", "there", "please", "thanks", "thank", "hello", "example",
        "also", "then", "thus", "however", "therefore", "moreover",
        "besides", "still", "already", "always", "never", "often",
        "sometimes", "very", "much", "many", "enough", "such", "about",
        "according", "despite", "except", "another", "other", "others",
        "same", "only", "just", "even", "again", "once", "twice",
        "maybe", "perhaps", "indeed", "actually", "otherwise", "instead",
    }
)

# Calendar words are capitalised in English and at the start of a French
# sentence, and are never a person on their own.
CALENDAR_WORDS = frozenset(
    {
        "janvier", "février", "mars", "avril", "mai", "juin", "juillet",
        "août", "septembre", "octobre", "novembre", "décembre",
        "january", "february", "april", "june", "july",
        "august", "september", "october", "november", "december",
        "lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche",
        "monday", "tuesday", "wednesday", "thursday", "friday",
        "saturday", "sunday",
    }
)

NAME_STOPWORDS = NAME_STOPWORDS | COMMON_WORDS | CALENDAR_WORDS

_EDGE_PUNCT = ".,;:!?\"'«»…()-"


def _looks_like_name_word(word: str) -> bool:
    core = word.strip(_EDGE_PUNCT)
    if len(core) < 2 or core.casefold() in NAME_STOPWORDS:
        return False
    return core[0].isupper() and any(char.islower() for char in core[1:])


def keep_span(entity_type: str, value: str, allowlist: frozenset[str]) -> bool:
    if entity_type != "SECRET" and value.strip().casefold() in allowlist:
        return False
    if entity_type == "PERSON":
        if IMPOSSIBLE_NAME_RE.search(value):
            return False
        if not any(_looks_like_name_word(word) for word in value.split()):
            return False
    return True


@dataclass(frozen=True)
class Detection:
    value: str
    token: str
    entity_type: str
    lang: str


@dataclass(frozen=True)
class MergedSpan:
    start: int
    end: int
    entity_type: str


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
        self._allowlist = load_allowlist(settings.allowlist_path)
        self._span_cache: dict[str, list[tuple[MergedSpan, str]]] = {}
        self._span_cache_max = SPAN_CACHE_MAX

    def anonymize(self, text: str, vault: TokenVault) -> tuple[str, list[Detection]]:
        spans = self._span_cache.get(text)
        if spans is None:
            spans = self._detect(text)
            self._span_cache[text] = spans
            while len(self._span_cache) > self._span_cache_max:
                self._span_cache.pop(next(iter(self._span_cache)))
        detections: list[Detection] = []
        out = text
        for span, lang in sorted(spans, key=lambda item: item[0].start, reverse=True):
            value = text[span.start : span.end]
            token = vault.tokenize(value, span.entity_type)
            out = out[: span.start] + token + out[span.end :]
            detections.append(Detection(value, token, span.entity_type, lang))
        return out, detections

    def _detect(self, text: str) -> list[tuple[MergedSpan, str]]:
        candidates = []
        for lang in self._languages:
            for result in self._analyzer.analyze(
                text=text,
                language=lang,
                entities=PRESIDIO_ENTITIES + ["SECRET"],
            ):
                candidates.append((result, lang))
        return [
            (span, lang)
            for span, lang in self._merge_overlaps(candidates)
            if keep_span(span.entity_type, text[span.start : span.end], self._allowlist)
        ]

    @staticmethod
    def _merge_overlaps(
        candidates: list[tuple[RecognizerResult, str]],
    ) -> list[tuple[MergedSpan, str]]:
        by_type: dict[str, list[tuple[RecognizerResult, str]]] = defaultdict(list)
        for item in candidates:
            by_type[item[0].entity_type].append(item)

        # Within one entity type, overlapping spans describe the same thing seen
        # from two models (a partial and a full name, say), so unioning them is
        # what we want. Across types it is not: a wide spurious span would
        # swallow both the precise detections it covers and the ordinary words
        # between them.
        unioned: list[tuple[MergedSpan, str, float]] = []
        for entity_type, items in by_type.items():
            ordered = sorted(items, key=lambda item: item[0].start)
            groups: list[list[tuple[RecognizerResult, str]]] = []
            group_end = None
            for item in ordered:
                result, _ = item
                if groups and result.start < group_end:
                    groups[-1].append(item)
                    group_end = max(group_end, result.end)
                else:
                    groups.append([item])
                    group_end = result.end
            for group in groups:
                winner, winner_lang = max(group, key=lambda item: item[0].score)
                start = min(result.start for result, _ in group)
                end = max(result.end for result, _ in group)
                unioned.append(
                    (MergedSpan(start, end, entity_type), winner_lang, winner.score)
                )

        # Highest confidence wins, longest breaks ties, and anything still
        # overlapping a kept span is dropped rather than absorbed.
        kept: list[tuple[MergedSpan, str]] = []
        for span, lang, _ in sorted(
            unioned, key=lambda item: (-item[2], item[0].start - item[0].end)
        ):
            if any(span.start < other.end and other.start < span.end for other, _ in kept):
                continue
            kept.append((span, lang))
        return sorted(kept, key=lambda item: item[0].start)
