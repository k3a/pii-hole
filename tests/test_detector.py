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
        "aws=AKIAIOSFODNN7EXAMPLE"
    )
    out, detections = detector.anonymize(text, vault)
    assert {d.entity_type for d in detections} == {"SECRET"}
    assert len(detections) == 3
    assert "sk-ant-abc123def456ghi789" not in out
    assert "AKIAIOSFODNN7EXAMPLE" not in out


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
