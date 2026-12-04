import httpx
import respx
from fastapi.testclient import TestClient

from piihole.proxy import create_app

from conftest import FakeDetector


@respx.mock
def test_health(app_settings):
    app = create_app(app_settings, detector=FakeDetector())
    with TestClient(app) as client:
        resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok", "detector_ready": True}


@respx.mock
def test_passthrough_forwards_other_routes(app_settings):
    route = respx.post("https://api.anthropic.com/v1/models/refresh").mock(
        return_value=httpx.Response(200, json={"ok": True})
    )
    app = create_app(app_settings, detector=FakeDetector())
    with TestClient(app) as client:
        resp = client.post(
            "/v1/models/refresh",
            json={"reason": "test"},
            headers={"x-api-key": "sk-test"},
        )
    assert resp.status_code == 200
    assert resp.json() == {"ok": True}
    assert route.calls.last.request.headers["x-api-key"] == "sk-test"


@respx.mock
def test_passthrough_relays_upstream_errors(app_settings):
    respx.get("https://api.anthropic.com/v1/models").mock(
        return_value=httpx.Response(429, json={"error": "rate_limited"})
    )
    app = create_app(app_settings, detector=FakeDetector())
    with TestClient(app) as client:
        resp = client.get("/v1/models")
    assert resp.status_code == 429


@respx.mock
def test_passthrough_preserves_repeated_query_params(app_settings):
    route = respx.get("https://api.anthropic.com/v1/models").mock(
        return_value=httpx.Response(200, json={"data": []})
    )
    app = create_app(app_settings, detector=FakeDetector())
    with TestClient(app) as client:
        client.get("/v1/models", params=[("a", "1"), ("a", "2"), ("b", "3")])
    assert route.calls.last.request.url.query == b"a=1&a=2&b=3"


@respx.mock
def test_passthrough_forwards_head(app_settings):
    route = respx.head("https://api.anthropic.com/api/hello").mock(
        return_value=httpx.Response(200, headers={"x-upstream": "1"})
    )
    app = create_app(app_settings, detector=FakeDetector())
    with TestClient(app) as client:
        resp = client.head("/api/hello", headers={"x-api-key": "sk-test"})
    assert resp.status_code == 200
    assert resp.headers["x-upstream"] == "1"
    assert route.called


@respx.mock
def test_passthrough_forwards_any_method(app_settings):
    app = create_app(app_settings, detector=FakeDetector())
    with TestClient(app) as client:
        for method in ("GET", "HEAD", "POST", "PUT", "DELETE", "PATCH", "OPTIONS"):
            route = respx.route(method=method, url="https://api.anthropic.com/x").mock(
                return_value=httpx.Response(204)
            )
            resp = client.request(method, "/x")
            assert resp.status_code == 204, method
            assert route.called, method
