from presidio_analyzer import RecognizerResult

from piihole.detector import Detector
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


def test_merge_overlaps_leaves_non_overlapping_spans_untouched():
    left = RecognizerResult(entity_type="PERSON", start=0, end=5, score=0.6)
    right = RecognizerResult(entity_type="EMAIL_ADDRESS", start=10, end=15, score=0.8)
    merged = Detector._merge_overlaps([(left, "en"), (right, "fr")])
    assert len(merged) == 2
    spans = {(span.start, span.end, span.entity_type) for span, _ in merged}
    assert spans == {(0, 5, "PERSON"), (10, 15, "EMAIL_ADDRESS")}
