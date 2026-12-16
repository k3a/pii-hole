import time
from dataclasses import replace

import pytest
from presidio_analyzer import RecognizerResult

from piihole.config import Settings

from piihole.detector import Detector, keep_span
from piihole.mapping import TokenVault


def test_detects_email_but_not_person_names(detector):
    vault = TokenVault()
    text = "Contacte Jean Dupont sur jean.dupont@example.com pour le dossier."
    out, detections = detector.anonymize(text, vault)
    assert {d.entity_type for d in detections} == {"EMAIL_ADDRESS"}
    assert "jean.dupont@example.com" not in out
    assert "Jean Dupont" in out


def test_detects_secrets(detector):
    vault = TokenVault()
    text = (
        "key=sk-ant-abc123def456ghi789 gh=ghp_abcdefghij1234567890 "
        "aws=AKIAIOSFODNN7EXAMPLE "
        "jwt=eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0."
        "dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk "
        "password=hunter2secret"
    )
    out, detections = detector.anonymize(text, vault)
    assert {d.entity_type for d in detections} == {"SECRET"}
    assert len(detections) == 5
    assert "sk-ant-abc123def456ghi789" not in out
    assert "AKIAIOSFODNN7EXAMPLE" not in out
    assert (
        "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0."
        "dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk" not in out
    )
    assert "hunter2secret" not in out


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


def test_repeated_text_is_served_from_cache_without_reanalysis(detector, monkeypatch):
    vault = TokenVault()
    text = "Relance jean.dupont@example.com pour le devis."
    first, first_detections = detector.anonymize(text, vault)
    calls = []
    original = detector._detect

    def counting_detect(*args, **kwargs):
        calls.append(1)
        return original(*args, **kwargs)

    monkeypatch.setattr(detector, "_detect", counting_detect)
    second, second_detections = detector.anonymize(text, vault)
    assert calls == []
    assert second == first
    assert second_detections == first_detections


def test_span_cache_evicts_oldest_entries_beyond_its_limit(detector, monkeypatch):
    monkeypatch.setattr(detector, "_span_cache", {})
    monkeypatch.setattr(detector, "_span_cache_max", 3)
    vault = TokenVault()
    for index in range(6):
        detector.anonymize(f"Ligne banale numero {index}.", vault)
    assert len(detector._span_cache) == 3


def test_span_cache_keeps_the_most_recent_text(detector, monkeypatch):
    monkeypatch.setattr(detector, "_span_cache", {})
    monkeypatch.setattr(detector, "_span_cache_max", 2)
    vault = TokenVault()
    for index in range(4):
        detector.anonymize(f"Phrase ordinaire {index}.", vault)
    assert "Phrase ordinaire 3." in detector._span_cache
    assert "Phrase ordinaire 0." not in detector._span_cache


def test_cached_text_replays_tokens_through_the_live_vault(detector):
    text = "Note pour marie.durand@example.net uniquement."
    vault_a = TokenVault()
    out_a, detections_a = detector.anonymize(text, vault_a)
    vault_b = TokenVault()
    vault_b.tokenize("autre@example.org", "EMAIL_ADDRESS")
    out_b, detections_b = detector.anonymize(text, vault_b)
    assert detections_a[0].token == "[EMAIL_1]"
    assert detections_b[0].token == "[EMAIL_2]"
    assert "[EMAIL_2]" in out_b
    assert vault_b.resolve("[EMAIL_2]") == "marie.durand@example.net"


def test_merge_overlaps_unions_overlapping_spans_of_one_type():
    weak = RecognizerResult(entity_type="PERSON", start=5, end=11, score=0.4)
    strong = RecognizerResult(entity_type="PERSON", start=0, end=19, score=0.9)
    [span] = Detector._merge_overlaps([weak, strong])
    assert (span.start, span.end, span.entity_type) == (0, 19, "PERSON")


def test_merge_overlaps_transitive_chain_merges_into_one_span():
    first = RecognizerResult(entity_type="PERSON", start=0, end=5, score=0.5)
    middle = RecognizerResult(entity_type="PERSON", start=4, end=10, score=0.9)
    last = RecognizerResult(entity_type="PERSON", start=9, end=15, score=0.3)
    [span] = Detector._merge_overlaps([first, middle, last])
    assert (span.start, span.end, span.entity_type) == (0, 15, "PERSON")


def test_merge_overlaps_does_not_union_across_entity_types():
    wide = RecognizerResult(entity_type="PERSON", start=0, end=75, score=0.85)
    secret = RecognizerResult(entity_type="SECRET", start=8, end=37, score=0.9)
    [span] = Detector._merge_overlaps([wide, secret])
    assert (span.start, span.end, span.entity_type) == (8, 37, "SECRET")


def test_merge_overlaps_keeps_entity_hidden_behind_a_wide_span():
    wide = RecognizerResult(entity_type="PERSON", start=0, end=75, score=0.85)
    secret = RecognizerResult(entity_type="SECRET", start=8, end=37, score=0.9)
    ip = RecognizerResult(entity_type="IP_ADDRESS", start=63, end=75, score=0.6)
    merged = Detector._merge_overlaps([wide, secret, ip])
    assert {span.entity_type: (span.start, span.end) for span in merged} == {
        "SECRET": (8, 37),
        "IP_ADDRESS": (63, 75),
    }


def test_spurious_wide_person_does_not_swallow_surrounding_text(detector):
    vault = TokenVault()
    text = (
        "Email Marie Lefevre at marie.lefevre@acme.fr about the incident, "
        "her key sk-ant-api03-Xk9dQ2mPvT4wR7nB is leaked "
        "and the box is 203.0.113.42."
    )
    out, detections = detector.anonymize(text, vault)
    types = {d.entity_type for d in detections}
    assert "SECRET" in types
    assert "IP_ADDRESS" in types
    assert "sk-ant-api03-Xk9dQ2mPvT4wR7nB" not in out
    assert "203.0.113.42" not in out
    assert "is leaked" in out
    assert "about the incident" in out
    secret = next(d for d in detections if d.entity_type == "SECRET")
    assert secret.value == "sk-ant-api03-Xk9dQ2mPvT4wR7nB"


def test_merge_overlaps_leaves_non_overlapping_spans_untouched():
    left = RecognizerResult(entity_type="PERSON", start=0, end=5, score=0.6)
    right = RecognizerResult(entity_type="EMAIL_ADDRESS", start=10, end=15, score=0.8)
    merged = Detector._merge_overlaps([right, left])
    assert [(s.start, s.end, s.entity_type) for s in merged] == [
        (0, 5, "PERSON"),
        (10, 15, "EMAIL_ADDRESS"),
    ]


def test_merge_overlaps_tie_goes_to_the_longer_span():
    short = RecognizerResult(entity_type="PERSON", start=5, end=9, score=1.0)
    long = RecognizerResult(entity_type="EMAIL_ADDRESS", start=0, end=20, score=1.0)
    [span] = Detector._merge_overlaps([short, long])
    assert span.entity_type == "EMAIL_ADDRESS"


def test_merge_overlaps_drops_a_candidate_touching_either_neighbour():
    results = [
        RecognizerResult(entity_type="A", start=0, end=10, score=1.0),
        RecognizerResult(entity_type="B", start=20, end=30, score=1.0),
        RecognizerResult(entity_type="C", start=8, end=22, score=0.5),
        RecognizerResult(entity_type="D", start=10, end=20, score=0.4),
    ]
    merged = Detector._merge_overlaps(results)
    assert [(s.start, s.end, s.entity_type) for s in merged] == [
        (0, 10, "A"),
        (10, 20, "D"),
        (20, 30, "B"),
    ]


def test_keep_span_drops_allowlisted_value():
    assert keep_span("PERSON", "Docker", frozenset({"docker"})) is False


def test_keep_span_strips_and_casefolds():
    assert keep_span("IP_ADDRESS", " DOCKER ", frozenset({"docker"})) is False


def test_keep_span_keeps_everything_not_allowlisted():
    assert keep_span("PERSON", "Marie Dubois", frozenset({"docker"})) is True


def test_keep_span_never_allowlists_secret():
    assert keep_span("SECRET", "Docker", frozenset({"docker"})) is True


def test_builtin_allowlist_spares_technical_terms(detector):
    vault = TokenVault()
    out, detections = detector.anonymize("Docker", vault)
    assert out == "Docker"
    assert detections == []
    out, detections = detector.anonymize(
        "Invoke the Skill tool before anything else.", vault
    )
    assert "Skill" in out
    assert detections == []


def test_person_span_with_markdown_syntax_not_masked(detector):
    vault = TokenVault()
    text = "| If a skill applies | Use it |"
    out, detections = detector.anonymize(text, vault)
    assert out == text
    assert detections == []


def test_secret_stays_masked_even_when_allowlisted(detector, monkeypatch):
    key = "sk-abcdefghijklmnop123456"
    monkeypatch.setattr(detector, "_allowlist", detector._allowlist | {key.casefold()})
    vault = TokenVault()
    out, detections = detector.anonymize(f"api key: {key}", vault)
    assert key not in out
    assert any(d.entity_type == "SECRET" for d in detections)


@pytest.fixture(scope="module")
def banlist_detector(tmp_path_factory):
    directory = tmp_path_factory.mktemp("banlist")
    (directory / "PERSON.txt").write_text(
        "# people\nmarie\\s+dubois\n\\bjean-luc\\b\n", encoding="utf-8"
    )
    (directory / "customer_id.txt").write_text(r"\bCUST-\d{6}\b" + "\n", encoding="utf-8")
    (directory / "IP_ADDRESS.txt").write_text(r"\bdb-prod-\d+\b" + "\n", encoding="utf-8")
    settings = replace(
        Settings.from_env(),
        allowlist_path="/nonexistent/piihole-allowlist.txt",
        banlist_path=str(directory),
    )
    return Detector(settings)


def test_banlist_person_is_masked_case_insensitively(banlist_detector):
    text = "Rendez-vous avec MARIE   Dubois et jean-luc."
    out, detections = banlist_detector.anonymize(text, TokenVault())
    assert {d.entity_type for d in detections} == {"PERSON"}
    assert {d.value for d in detections} == {"MARIE   Dubois", "jean-luc"}
    assert out == text.replace("MARIE   Dubois", detections_token(detections, "MARIE   Dubois")).replace(
        "jean-luc", detections_token(detections, "jean-luc")
    )


def detections_token(detections, value):
    return next(d.token for d in detections if d.value == value)


def test_banlist_defines_new_types_with_their_own_label(banlist_detector):
    vault = TokenVault()
    text = "client cust-123456 ok"
    out, detections = banlist_detector.anonymize(text, vault)
    [detection] = detections
    assert detection.entity_type == "CUSTOMER_ID"
    assert detection.token.startswith("[CUSTOMER_ID_")
    assert out == f"client {detection.token} ok"
    assert vault.detokenize(out) == text


def test_banlist_extends_builtin_types(banlist_detector):
    out, detections = banlist_detector.anonymize("ping db-prod-7 now", TokenVault())
    [detection] = detections
    assert detection.entity_type == "IP_ADDRESS"
    assert detection.value == "db-prod-7"
    assert "db-prod-7" not in out
    out, _ = banlist_detector.anonymize("ssh vers 94.23.250.194 ici", TokenVault())
    assert "94.23.250.194" not in out


def test_banned_value_inside_a_larger_detection_is_still_masked(banlist_detector):
    out, detections = banlist_detector.anonymize(
        "mail cust-123456@example.com", TokenVault()
    )
    assert "cust-123456" not in out
    assert detections


def test_allowlist_still_overrides_banlist(banlist_detector, monkeypatch):
    monkeypatch.setattr(
        banlist_detector, "_allowlist", banlist_detector._allowlist | {"cust-123456"}
    )
    monkeypatch.setattr(banlist_detector, "_span_cache", {})
    text = "client cust-123456 ok"
    assert banlist_detector.anonymize(text, TokenVault())[0] == text


def test_tokens_are_numbered_in_reading_order(detector):
    vault = TokenVault()
    out, detections = detector.anonymize("a@example.com puis b@example.com", vault)
    first, second = detections
    assert [first.value, second.value] == ["a@example.com", "b@example.com"]
    assert out == f"{first.token} puis {second.token}"
    assert first.token.endswith("_1]") and second.token.endswith("_2]")


def test_many_detections_stay_fast(detector):
    text = " ".join(f"user{i}@example.com" for i in range(20_000))
    start = time.perf_counter()
    out, detections = detector.anonymize(text, TokenVault())
    assert time.perf_counter() - start < 10
    assert len(detections) == 20_000
    assert "@example.com" not in out


def test_runaway_banlist_regex_raises_instead_of_spinning(tmp_path):
    (tmp_path / "SECRET.txt").write_text("(a|aa)+$\n", encoding="utf-8")
    detector = Detector(
        replace(
            Settings.from_env(),
            allowlist_path="/nonexistent/piihole-allowlist.txt",
            banlist_path=str(tmp_path),
            detection_timeout=0.3,
        )
    )
    start = time.perf_counter()
    with pytest.raises(TimeoutError):
        detector.anonymize("a" * 5000 + "b", TokenVault())
    assert time.perf_counter() - start < 5


def test_builtin_secret_reports_its_pattern_name(detector):
    _, detections = detector.anonymize("key sk-" + "abcd1234" * 3, TokenVault())
    [detection] = detections
    assert detection.rule == "api-key-sk"


def test_builtin_pattern_recognizer_reports_pattern_name(detector):
    _, detections = detector.anonymize("ssh to 10.1.2.3 now", TokenVault())
    [detection] = detections
    assert detection.entity_type == "IP_ADDRESS"
    assert detection.rule == "IPv4"


def test_banlist_detection_reports_file_and_line(banlist_detector):
    _, detections = banlist_detector.anonymize("client cust-123456 ok", TokenVault())
    [detection] = detections
    assert detection.rule.endswith("customer_id.txt:1")


def test_banlist_rule_wins_over_builtin_on_the_same_span(banlist_detector):
    _, detections = banlist_detector.anonymize("ping db-prod-7 now", TokenVault())
    [detection] = detections
    assert detection.rule.endswith("IP_ADDRESS.txt:1")


def test_vault_remembers_the_rule_per_token(banlist_detector):
    vault = TokenVault()
    _, [detection] = banlist_detector.anonymize("client cust-123456 ok", vault)
    assert vault.rule(detection.token) == detection.rule


def _anonymize(text, **overrides):
    detector = Detector(replace(Settings(banlist_path="/nonexistent"), **overrides))
    return detector.anonymize(text, TokenVault())[0]


def test_every_builtin_detector_can_be_disabled():
    from piihole.detector import BUILTIN_DETECTORS

    samples = {
        "EMAIL_ADDRESS": "a.b@example.com",
        "PHONE_NUMBER": "call +33 6 12 34 56 78",
        "CREDIT_CARD": "card 4111 1111 1111 1111",
        "IP_ADDRESS": "host 203.0.113.7",
        "IBAN_CODE": "iban FR14 2004 1010 0505 0001 3M02 606",
        "SECRET": "key sk-abcdefghijklmnopqrstuvwx",
    }
    assert set(samples) == set(BUILTIN_DETECTORS)
    for name, text in samples.items():
        assert _anonymize(text) != text, name
        assert _anonymize(text, disabled_detectors=(name,)) == text, name


def test_disabling_one_detector_keeps_the_others():
    out = _anonymize(
        "a@example.com 203.0.113.7", disabled_detectors=("IP_ADDRESS",)
    )
    assert "203.0.113.7" in out and "a@example.com" not in out


def test_unknown_disabled_detector_fails_at_startup():
    with pytest.raises(ValueError, match="PERSON"):
        Detector(Settings(disabled_detectors=("PERSON",)))
