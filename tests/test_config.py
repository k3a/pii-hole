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
