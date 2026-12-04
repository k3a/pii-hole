import pytest
from fastapi.testclient import TestClient

from piihole.config import Settings
from piihole.proxy import create_app

from conftest import FakeDetector


def get(tmp_path, cidrs, peer, path="/api/events"):
    settings = Settings(
        db_path=str(tmp_path / "audit.db"),
        allowed_hosts=("localhost", "testserver"),
        allowed_cidrs=cidrs,
    )
    app = create_app(settings, detector=FakeDetector())
    with TestClient(app, client=(peer, 50000)) as client:
        return client.get(path)


def test_no_cidrs_means_no_restriction(tmp_path):
    assert get(tmp_path, (), "203.0.113.9").status_code == 200


@pytest.mark.parametrize(
    "cidrs,peer",
    [
        (("127.0.0.0/8",), "127.0.0.1"),
        (("10.0.0.0/24", "192.168.1.0/24"), "192.168.1.77"),
        (("::1/128",), "::1"),
        (("10.0.0.5",), "10.0.0.5"),
        (("10.0.0.0/8",), "::ffff:10.1.2.3"),
    ],
)
def test_peer_inside_cidr_is_accepted(tmp_path, cidrs, peer):
    assert get(tmp_path, cidrs, peer).status_code == 200


@pytest.mark.parametrize(
    "cidrs,peer",
    [
        (("10.0.0.0/24",), "10.0.1.1"),
        (("127.0.0.0/8",), "203.0.113.9"),
        (("127.0.0.0/8",), "not-an-ip"),
    ],
)
def test_peer_outside_cidr_is_rejected(tmp_path, cidrs, peer):
    resp = get(tmp_path, cidrs, peer)
    assert resp.status_code == 403
    assert resp.json()["error"]["type"] == "piihole_forbidden_source"


def test_forwarded_for_header_is_not_trusted(tmp_path):
    settings = Settings(
        db_path=str(tmp_path / "audit.db"),
        allowed_hosts=("localhost", "testserver"),
        allowed_cidrs=("10.0.0.0/8",),
    )
    app = create_app(settings, detector=FakeDetector())
    with TestClient(app, client=("203.0.113.9", 1)) as client:
        resp = client.get("/health", headers={"x-forwarded-for": "10.0.0.1"})
    assert resp.status_code == 403


def test_invalid_cidr_fails_fast(tmp_path):
    with pytest.raises(ValueError):
        create_app(
            Settings(db_path=str(tmp_path / "a.db"), allowed_cidrs=("nope",)),
            detector=FakeDetector(),
        )


def test_env_parsing(monkeypatch):
    monkeypatch.setenv("PIIHOLE_ALLOWED_CIDRS", "10.0.0.0/8, 127.0.0.1/32")
    assert Settings.from_env().allowed_cidrs == ("10.0.0.0/8", "127.0.0.1/32")
    monkeypatch.delenv("PIIHOLE_ALLOWED_CIDRS")
    assert Settings.from_env().allowed_cidrs == ()
