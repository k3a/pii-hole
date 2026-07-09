import httpx
import respx
from fastapi.testclient import TestClient

from piihole.proxy import create_app

from conftest import FakeDetector

UPSTREAM = "https://api.anthropic.com/v1/messages"


@respx.mock
def test_stats_and_events_after_a_request(app_settings):
    respx.post(UPSTREAM).mock(
        return_value=httpx.Response(
            200,
            json={"id": "m", "type": "message", "content": [{"type": "text", "text": "ok"}]},
        )
    )
    app = create_app(app_settings, detector=FakeDetector())
    with TestClient(app) as client:
        client.post(
            "/v1/messages",
            json={
                "model": "claude-sonnet-5",
                "messages": [
                    {"role": "user", "content": "mail: jean.dupont@example.com"}
                ],
            },
        )
        stats = client.get("/api/stats").json()
        events = client.get("/api/events", params={"limit": 10}).json()
    assert stats["total_events"] == 1
    assert stats["by_type"]["EMAIL_ADDRESS"] == 1
    assert events[0]["token"] == "[EMAIL_1]"


@respx.mock
def test_dashboard_serves_html(app_settings):
    app = create_app(app_settings, detector=FakeDetector())
    with TestClient(app) as client:
        resp = client.get("/dashboard")
    assert resp.status_code == 200
    assert "text/html" in resp.headers["content-type"]
    assert "pii-hole" in resp.text
