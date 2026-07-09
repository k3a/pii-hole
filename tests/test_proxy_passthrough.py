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
    route = respx.post("https://api.anthropic.com/v1/messages/count_tokens").mock(
        return_value=httpx.Response(200, json={"input_tokens": 42})
    )
    app = create_app(app_settings, detector=FakeDetector())
    with TestClient(app) as client:
        resp = client.post(
            "/v1/messages/count_tokens",
            json={"model": "claude-sonnet-5", "messages": []},
            headers={"x-api-key": "sk-test"},
        )
    assert resp.status_code == 200
    assert resp.json() == {"input_tokens": 42}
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
