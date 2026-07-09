import respx
from fastapi.testclient import TestClient

from piihole.config import Settings
from piihole.proxy import create_app

from conftest import FakeDetector


@respx.mock
def test_foreign_host_header_is_rejected(tmp_path):
    settings = Settings(db_path=str(tmp_path / "audit.db"))
    app = create_app(settings, detector=FakeDetector())
    with TestClient(app) as client:
        resp = client.get("/api/events", headers={"host": "evil.example.com"})
    assert resp.status_code == 400


@respx.mock
def test_localhost_host_header_is_accepted(tmp_path):
    settings = Settings(db_path=str(tmp_path / "audit.db"))
    app = create_app(settings, detector=FakeDetector())
    with TestClient(app) as client:
        resp = client.get("/api/events", headers={"host": "localhost:8055"})
    assert resp.status_code == 200


@respx.mock
def test_configured_host_is_accepted(tmp_path):
    settings = Settings(db_path=str(tmp_path / "audit.db"), host="192.168.1.50")
    app = create_app(settings, detector=FakeDetector())
    with TestClient(app) as client:
        resp = client.get("/api/events", headers={"host": "192.168.1.50:8055"})
    assert resp.status_code == 200


def test_allowed_hosts_env_override(monkeypatch):
    monkeypatch.setenv("PIIHOLE_ALLOWED_HOSTS", "piihole.internal, localhost")
    settings = Settings.from_env()
    assert settings.allowed_hosts == ("piihole.internal", "localhost")


def test_allowed_hosts_default():
    assert Settings().allowed_hosts == ("localhost", "127.0.0.1", "[::1]")
