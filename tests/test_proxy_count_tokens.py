import json
from dataclasses import replace

import httpx
import respx
from fastapi.testclient import TestClient

from piihole.masking import mask_value
from piihole.proxy import create_app

from conftest import FailingDetector, FakeDetector

UPSTREAM = "https://api.anthropic.com/v1/messages/count_tokens"

REQUEST_BODY = {
    "model": "claude-sonnet-5",
    "system": "Assistant de Jean Dupont",
    "messages": [
        {"role": "user", "content": "Écris à jean.dupont@example.com"}
    ],
}


@respx.mock
def test_count_tokens_anonymizes_before_upstream(app_settings):
    route = respx.post(UPSTREAM).mock(
        return_value=httpx.Response(200, json={"input_tokens": 42})
    )
    app = create_app(app_settings, detector=FakeDetector())
    with TestClient(app) as client:
        resp = client.post(
            "/v1/messages/count_tokens",
            json=REQUEST_BODY,
            headers={"x-api-key": "sk-test"},
        )
    assert resp.status_code == 200
    assert resp.json() == {"input_tokens": 42}
    sent = json.loads(route.calls.last.request.content)
    assert "jean.dupont@example.com" not in json.dumps(sent)
    assert "Jean Dupont" not in json.dumps(sent)
    assert "[EMAIL_1]" in sent["messages"][0]["content"]
    assert route.calls.last.request.headers["x-api-key"] == "sk-test"


@respx.mock
def test_count_tokens_records_request_audit(app_settings):
    respx.post(UPSTREAM).mock(
        return_value=httpx.Response(200, json={"input_tokens": 7})
    )
    app = create_app(app_settings, detector=FakeDetector())
    with TestClient(app) as client:
        client.post("/v1/messages/count_tokens", json=REQUEST_BODY)
    import asyncio

    from piihole.audit import AuditLog

    async def read():
        log = AuditLog(app_settings.db_path, 30)
        await log.open()
        rows = await log.recent()
        await log.close()
        return rows

    rows = asyncio.run(read())
    assert {row["direction"] for row in rows} == {"request"}
    assert {row["value"] for row in rows} == {
        mask_value("jean.dupont@example.com"),
        mask_value("Jean Dupont"),
    }


@respx.mock
def test_count_tokens_fail_open_forwards_in_clear_with_header(app_settings):
    route = respx.post(UPSTREAM).mock(
        return_value=httpx.Response(200, json={"input_tokens": 42})
    )
    app = create_app(app_settings, detector=FailingDetector())
    with TestClient(app) as client:
        resp = client.post("/v1/messages/count_tokens", json=REQUEST_BODY)
    assert resp.status_code == 200
    assert resp.headers["X-Piihole-Bypassed"] == "true"
    sent = json.loads(route.calls.last.request.content)
    assert "jean.dupont@example.com" in sent["messages"][0]["content"]


@respx.mock
def test_count_tokens_strict_mode_returns_503(app_settings):
    respx.post(UPSTREAM).mock(
        return_value=httpx.Response(200, json={"input_tokens": 42})
    )
    app = create_app(replace(app_settings, strict=True), detector=FailingDetector())
    with TestClient(app) as client:
        resp = client.post("/v1/messages/count_tokens", json=REQUEST_BODY)
    assert resp.status_code == 503
    assert resp.json()["error"]["type"] == "piihole_detection_error"


@respx.mock
def test_count_tokens_relays_upstream_errors_raw(app_settings):
    respx.post(UPSTREAM).mock(
        return_value=httpx.Response(
            429,
            content=b'{"error": {"type": "rate_limit_error"}}',
            headers={"content-type": "application/json"},
        )
    )
    app = create_app(app_settings, detector=FakeDetector())
    with TestClient(app) as client:
        resp = client.post("/v1/messages/count_tokens", json=REQUEST_BODY)
    assert resp.status_code == 429
    assert resp.json()["error"]["type"] == "rate_limit_error"
