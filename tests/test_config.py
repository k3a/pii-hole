from piihole.config import Settings


def test_defaults():
    s = Settings()
    assert s.upstream == "https://api.anthropic.com"
    assert s.host == "127.0.0.1"
    assert s.port == 8055
    assert s.strict is False
    assert s.retention_days == 30
    assert s.detection_timeout == 2.0
    assert s.allowlist_path == "~/.config/piihole/allowlist.txt"


def test_from_env(monkeypatch):
    monkeypatch.setenv("PIIHOLE_UPSTREAM", "https://example.test")
    monkeypatch.setenv("PIIHOLE_PORT", "9000")
    monkeypatch.setenv("PIIHOLE_STRICT", "1")
    monkeypatch.setenv("PIIHOLE_RETENTION_DAYS", "7")
    monkeypatch.setenv("PIIHOLE_DETECTION_TIMEOUT", "5.5")
    s = Settings.from_env()
    assert s.upstream == "https://example.test"
    assert s.port == 9000
    assert s.strict is True
    assert s.retention_days == 7
    assert s.detection_timeout == 5.5


def test_detection_timeout_defaults_without_env(monkeypatch):
    monkeypatch.delenv("PIIHOLE_DETECTION_TIMEOUT", raising=False)
    assert Settings.from_env().detection_timeout == 2.0


def test_banlist_path_default_and_env(monkeypatch):
    assert Settings.from_env().banlist_path == "~/.config/piihole/banlist"
    monkeypatch.setenv("PIIHOLE_BANLIST", "/tmp/custom-banlist")
    assert Settings.from_env().banlist_path == "/tmp/custom-banlist"


def test_allowlist_path_from_env(monkeypatch):
    monkeypatch.setenv("PIIHOLE_ALLOWLIST", "/tmp/custom-allowlist.txt")
    assert Settings.from_env().allowlist_path == "/tmp/custom-allowlist.txt"


def test_keyvalue_defaults_and_env(monkeypatch):
    s = Settings()
    assert (s.keyvalue_secrets, s.keyvalue_min_length) == (False, 0)
    assert (s.keyvalue_min_entropy, s.keyvalue_mask_placeholders) == (0.0, False)
    monkeypatch.setenv("PIIHOLE_KEYVALUE", "1")
    monkeypatch.setenv("PIIHOLE_KEYVALUE_MIN_LENGTH", "8")
    monkeypatch.setenv("PIIHOLE_KEYVALUE_MIN_ENTROPY", "2.5")
    monkeypatch.setenv("PIIHOLE_KEYVALUE_PLACEHOLDERS", "1")
    s = Settings.from_env()
    assert s.keyvalue_secrets is True
    assert s.keyvalue_min_length == 8
    assert s.keyvalue_min_entropy == 2.5
    assert s.keyvalue_mask_placeholders is True


def test_openai_upstream_default_and_env(monkeypatch):
    assert Settings().openai_upstream == "https://api.openai.com"
    monkeypatch.setenv("PIIHOLE_OPENAI_UPSTREAM", "https://oa.test")
    assert Settings.from_env().openai_upstream == "https://oa.test"


def test_disabled_detectors_env(monkeypatch):
    assert Settings.from_env().disabled_detectors == ()
    monkeypatch.setenv("PIIHOLE_DISABLED_DETECTORS", "phone_number, IP_ADDRESS,")
    assert Settings.from_env().disabled_detectors == ("PHONE_NUMBER", "IP_ADDRESS")
