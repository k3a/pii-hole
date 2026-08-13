from presidio_analyzer import RecognizerResult

from piihole.detector import Detector, keep_span
from piihole.mapping import TokenVault


def test_detects_french_person_and_email(detector):
    vault = TokenVault()
    text = "Contacte Jean Dupont sur jean.dupont@example.com pour le dossier."
    out, detections = detector.anonymize(text, vault)
    types = {d.entity_type for d in detections}
    assert "EMAIL_ADDRESS" in types
    assert "PERSON" in types
    assert "jean.dupont@example.com" not in out
    assert "Jean Dupont" not in out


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
    original = detector._analyzer.analyze

    def counting_analyze(*args, **kwargs):
        calls.append(1)
        return original(*args, **kwargs)

    monkeypatch.setattr(detector._analyzer, "analyze", counting_analyze)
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


def test_merge_overlaps_unions_span_and_keeps_highest_scoring_type():
    weak = RecognizerResult(entity_type="PERSON", start=5, end=11, score=0.4)
    strong = RecognizerResult(entity_type="PERSON", start=0, end=19, score=0.9)
    merged = Detector._merge_overlaps([(weak, "en"), (strong, "fr")])
    assert len(merged) == 1
    span, lang = merged[0]
    assert (span.start, span.end) == (0, 19)
    assert span.entity_type == "PERSON"
    assert lang == "fr"


def test_merge_overlaps_transitive_chain_merges_into_one_span():
    first = RecognizerResult(entity_type="PERSON", start=0, end=5, score=0.5)
    middle = RecognizerResult(entity_type="PERSON", start=4, end=10, score=0.9)
    last = RecognizerResult(entity_type="PERSON", start=9, end=15, score=0.3)
    merged = Detector._merge_overlaps(
        [(first, "en"), (middle, "fr"), (last, "en")]
    )
    assert len(merged) == 1
    span, lang = merged[0]
    assert (span.start, span.end) == (0, 15)
    assert span.entity_type == "PERSON"
    assert lang == "fr"


def test_merge_overlaps_does_not_union_across_entity_types():
    spurious = RecognizerResult(entity_type="PERSON", start=0, end=75, score=0.85)
    secret = RecognizerResult(entity_type="SECRET", start=8, end=37, score=0.9)
    merged = Detector._merge_overlaps([(spurious, "fr"), (secret, "en")])
    assert len(merged) == 1
    span, _ = merged[0]
    assert (span.start, span.end) == (8, 37)
    assert span.entity_type == "SECRET"


def test_merge_overlaps_keeps_entity_hidden_behind_a_spurious_span():
    spurious = RecognizerResult(entity_type="PERSON", start=0, end=75, score=0.85)
    secret = RecognizerResult(entity_type="SECRET", start=8, end=37, score=0.9)
    ip = RecognizerResult(entity_type="IP_ADDRESS", start=63, end=75, score=0.6)
    merged = Detector._merge_overlaps([(spurious, "fr"), (secret, "en"), (ip, "en")])
    by_type = {span.entity_type: (span.start, span.end) for span, _ in merged}
    assert by_type == {"SECRET": (8, 37), "IP_ADDRESS": (63, 75)}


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
    merged = Detector._merge_overlaps([(left, "en"), (right, "fr")])
    assert len(merged) == 2
    spans = {(span.start, span.end, span.entity_type) for span, _ in merged}
    assert spans == {(0, 5, "PERSON"), (10, 15, "EMAIL_ADDRESS")}


def test_keep_span_drops_allowlisted_value():
    assert keep_span("PERSON", "Docker", frozenset({"docker"})) is False


def test_keep_span_strips_and_casefolds():
    assert keep_span("IP_ADDRESS", " DOCKER ", frozenset({"docker"})) is False


def test_keep_span_never_allowlists_secret():
    assert keep_span("SECRET", "Docker", frozenset({"docker"})) is True


def test_keep_span_drops_person_with_impossible_syntax():
    for value in (
        "| If",
        "<EXTREMELY_IMPORTANT",
        "Truncate `value` for `entity_type =",
        "Jean2",
        "ligne\nsuivante",
        "chemin/vers",
        "EXTREMELY_IMPORTANT",
    ):
        assert keep_span("PERSON", value, frozenset()) is False


def test_keep_span_keeps_real_names():
    assert keep_span("PERSON", "Jean Dupont", frozenset({"docker"})) is True
    assert keep_span("PERSON", "Marie-Claire d'Aubigné", frozenset()) is True
    for value in ("Claude", "Pi", "Bascule Boxtal", "Jean-Pierre"):
        assert keep_span("PERSON", value, frozenset()) is True


def test_keep_span_drops_lowercase_sentence_fragments():
    for value in (
        "lance ceci dans ton",
        "pas définir cette",
        "donc c'est à toi de lancer la commande",
        "you're rationalizing",
    ):
        assert keep_span("PERSON", value, frozenset()) is False


def test_keep_span_drops_capitalized_stopwords():
    for value in ("Je", "Je lance le", "The", "You"):
        assert keep_span("PERSON", value, frozenset()) is False


def test_keep_span_drops_all_caps_spans():
    for value in ("ABSOLUTELY MUST", "EXTREMELY"):
        assert keep_span("PERSON", value, frozenset()) is False


def test_keep_span_drops_capitalized_common_words():
    for value in (
        "Aucun",
        "Chaque",
        "Tout",
        "Toute",
        "Certains",
        "Voici",
        "Voilà",
        "Attention",
        "Merci",
        "Bonjour",
        "Exemple",
        "Note",
        "Each",
        "Every",
        "Some",
        "Here",
        "Please",
        "Thanks",
        "Hello",
        "Example",
    ):
        assert keep_span("PERSON", value, frozenset()) is False


def test_keep_span_drops_month_and_day_names():
    for value in (
        "Janvier",
        "Février",
        "Décembre",
        "January",
        "December",
        "despite April",
        "Lundi",
        "Samedi",
        "Monday",
        "Sunday",
    ):
        assert keep_span("PERSON", value, frozenset()) is False


def test_keep_span_keeps_name_sitting_next_to_a_stopword():
    for value in ("Lundi Dupont", "Chaque Durand", "April Fontaine"):
        assert keep_span("PERSON", value, frozenset()) is True


def test_keep_span_name_rule_is_person_only():
    assert keep_span("IP_ADDRESS", "lance ceci dans ton", frozenset()) is True


def test_keep_span_syntax_rule_is_person_only():
    assert keep_span("EMAIL_ADDRESS", "jean@exemple.fr", frozenset()) is True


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


def test_real_name_still_masked(detector):
    vault = TokenVault()
    out, detections = detector.anonymize("Rendez-vous avec Jean Dupont demain.", vault)
    assert "Jean Dupont" not in out
    assert any(d.entity_type == "PERSON" for d in detections)


def test_person_span_with_markdown_syntax_not_masked(detector):
    vault = TokenVault()
    text = "| If a skill applies | Use it |"
    out, detections = detector.anonymize(text, vault)
    assert out == text
    assert detections == []


def test_user_allowlist_term_is_honored(detector, monkeypatch):
    text = "Marie Dubois arrive demain."
    vault = TokenVault()
    out, detections = detector.anonymize(text, vault)
    assert any(d.value == "Marie Dubois" for d in detections)

    monkeypatch.setattr(detector, "_allowlist", detector._allowlist | {"marie dubois"})
    monkeypatch.setattr(detector, "_span_cache", {})
    out, _ = detector.anonymize(text, vault)
    assert out == text


def test_secret_stays_masked_even_when_allowlisted(detector, monkeypatch):
    key = "sk-abcdefghijklmnop123456"
    monkeypatch.setattr(detector, "_allowlist", detector._allowlist | {key.casefold()})
    vault = TokenVault()
    out, detections = detector.anonymize(f"api key: {key}", vault)
    assert key not in out
    assert any(d.entity_type == "SECRET" for d in detections)
