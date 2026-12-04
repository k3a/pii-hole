import json

import httpx
import respx
from fastapi.testclient import TestClient

from piihole.proxy import create_app

from conftest import FailingDetector, FakeDetector

UPSTREAM = "https://api.anthropic.com/v1/messages"


def upstream_reply(token_text: str) -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "id": "msg_1",
            "type": "message",
            "role": "assistant",
            "content": [{"type": "text", "text": token_text}],
        },
    )


@respx.mock
def test_anonymizes_request_and_detokenizes_response(app_settings):
    route = respx.post(UPSTREAM).mock(
        return_value=upstream_reply("Je réponds à [EMAIL_1] au sujet de [PERSON_1].")
    )
    app = create_app(app_settings, detector=FakeDetector())
    with TestClient(app) as client:
        resp = client.post(
            "/v1/messages",
            json={
                "model": "claude-sonnet-5",
                "messages": [
                    {
                        "role": "user",
                        "content": "Écris à jean.dupont@example.com de la part de Jean Dupont",
                    }
                ],
            },
            headers={"x-api-key": "sk-test"},
        )
    sent = json.loads(route.calls.last.request.content)
    assert "jean.dupont@example.com" not in json.dumps(sent)
    assert "[EMAIL_1]" in sent["messages"][0]["content"]
    body = resp.json()
    assert body["content"][0]["text"] == (
        "Je réponds à jean.dupont@example.com au sujet de Jean Dupont."
    )
    assert "X-Piihole-Bypassed" not in resp.headers


@respx.mock
def test_audit_records_masked_values(app_settings):
    respx.post(UPSTREAM).mock(return_value=upstream_reply("ok"))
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
    import asyncio

    from piihole.audit import AuditLog

    async def read():
        log = AuditLog(app_settings.db_path, 30)
        await log.open()
        rows = await log.recent()
        await log.close()
        return rows

    rows = asyncio.run(read())
    assert len(rows) == 1
    assert rows[0]["value"] == "jean.dupont@example.com"
    assert rows[0]["token"] == "[EMAIL_1]"
    assert rows[0]["direction"] == "request"


@respx.mock
def test_audit_records_response_restorations(app_settings):
    respx.post(UPSTREAM).mock(
        return_value=upstream_reply("Réponse à [EMAIL_1] pour [PERSON_1].")
    )
    app = create_app(app_settings, detector=FakeDetector())
    with TestClient(app) as client:
        client.post(
            "/v1/messages",
            json={
                "model": "claude-sonnet-5",
                "messages": [
                    {
                        "role": "user",
                        "content": "Écris à jean.dupont@example.com pour Jean Dupont",
                    }
                ],
            },
        )
    rows = read_audit(app_settings)
    responses = [r for r in rows if r["direction"] == "response"]
    assert {(r["entity_type"], r["value"], r["token"]) for r in responses} == {
        ("EMAIL_ADDRESS", "jean.dupont@example.com", "[EMAIL_1]"),
        ("PERSON", "Jean Dupont", "[PERSON_1]"),
    }


def read_audit(app_settings):
    import asyncio

    from piihole.audit import AuditLog

    async def read():
        log = AuditLog(app_settings.db_path, 30)
        await log.open()
        rows = await log.recent()
        await log.close()
        return rows

    return asyncio.run(read())


@respx.mock
def test_fail_open_forwards_in_clear_with_header(app_settings):
    route = respx.post(UPSTREAM).mock(return_value=upstream_reply("ok"))
    app = create_app(app_settings, detector=FailingDetector())
    with TestClient(app) as client:
        resp = client.post(
            "/v1/messages",
            json={
                "model": "claude-sonnet-5",
                "messages": [
                    {"role": "user", "content": "mail: jean.dupont@example.com"}
                ],
            },
        )
    assert resp.status_code == 200
    assert resp.headers["X-Piihole-Bypassed"] == "true"
    sent = json.loads(route.calls.last.request.content)
    assert "jean.dupont@example.com" in sent["messages"][0]["content"]


@respx.mock
def test_fail_open_bypass_emits_stderr_warning(app_settings, caplog):
    import logging

    respx.post(UPSTREAM).mock(return_value=upstream_reply("ok"))
    app = create_app(app_settings, detector=FailingDetector())
    with TestClient(app) as client, caplog.at_level(logging.WARNING, logger="piihole"):
        client.post(
            "/v1/messages",
            json={
                "model": "claude-sonnet-5",
                "messages": [
                    {"role": "user", "content": "mail: jean.dupont@example.com"}
                ],
            },
            headers={"x-api-key": "sk-secret-key"},
        )
    warnings = [r for r in caplog.records if r.name == "piihole"]
    assert len(warnings) == 1
    assert "RuntimeError" in warnings[0].getMessage()
    assert "jean.dupont@example.com" not in warnings[0].getMessage()
    assert "sk-secret-key" not in warnings[0].getMessage()


@respx.mock
def test_strict_mode_returns_503(app_settings):
    from dataclasses import replace

    respx.post(UPSTREAM).mock(return_value=upstream_reply("ok"))
    app = create_app(replace(app_settings, strict=True), detector=FailingDetector())
    with TestClient(app) as client:
        resp = client.post(
            "/v1/messages",
            json={"model": "claude-sonnet-5", "messages": [{"role": "user", "content": "x"}]},
        )
    assert resp.status_code == 503
    assert resp.json()["error"]["type"] == "piihole_detection_error"


@respx.mock
def test_upstream_headers_relayed_on_anonymized_200(app_settings):
    respx.post(UPSTREAM).mock(
        return_value=httpx.Response(
            200,
            json={
                "id": "msg_1",
                "type": "message",
                "role": "assistant",
                "content": [{"type": "text", "text": "ok"}],
            },
            headers={
                "request-id": "req_test_1",
                "anthropic-ratelimit-requests-remaining": "99",
                "connection": "keep-alive",
            },
        )
    )
    app = create_app(app_settings, detector=FakeDetector())
    with TestClient(app) as client:
        resp = client.post(
            "/v1/messages",
            json={"model": "claude-sonnet-5", "messages": [{"role": "user", "content": "x"}]},
        )
    assert resp.status_code == 200
    assert resp.headers["request-id"] == "req_test_1"
    assert resp.headers["anthropic-ratelimit-requests-remaining"] == "99"
    assert "connection" not in resp.headers


@respx.mock
def test_upstream_error_is_relayed(app_settings):
    respx.post(UPSTREAM).mock(
        return_value=httpx.Response(529, json={"error": {"type": "overloaded_error"}})
    )
    app = create_app(app_settings, detector=FakeDetector())
    with TestClient(app) as client:
        resp = client.post(
            "/v1/messages",
            json={"model": "claude-sonnet-5", "messages": [{"role": "user", "content": "x"}]},
        )
    assert resp.status_code == 529


@respx.mock
def test_upstream_non_json_error_is_relayed_raw(app_settings):
    respx.post(UPSTREAM).mock(
        return_value=httpx.Response(
            502, content=b"<html>Bad Gateway</html>", headers={"content-type": "text/html"}
        )
    )
    app = create_app(app_settings, detector=FakeDetector())
    with TestClient(app) as client:
        resp = client.post(
            "/v1/messages",
            json={"model": "claude-sonnet-5", "messages": [{"role": "user", "content": "x"}]},
        )
    assert resp.status_code == 502
    assert resp.content == b"<html>Bad Gateway</html>"
    assert resp.headers["content-type"].startswith("text/html")


@respx.mock
def test_upstream_429_relays_retry_after_and_ratelimit_headers(app_settings):
    respx.post(UPSTREAM).mock(
        return_value=httpx.Response(
            429,
            json={"error": {"type": "rate_limit_error"}},
            headers={
                "retry-after": "42",
                "anthropic-ratelimit-requests-remaining": "0",
                "connection": "keep-alive",
            },
        )
    )
    app = create_app(app_settings, detector=FakeDetector())
    with TestClient(app) as client:
        resp = client.post(
            "/v1/messages",
            json={"model": "claude-sonnet-5", "messages": [{"role": "user", "content": "x"}]},
        )
    assert resp.status_code == 429
    assert resp.headers["retry-after"] == "42"
    assert resp.headers["anthropic-ratelimit-requests-remaining"] == "0"
    assert "connection" not in resp.headers


@respx.mock
def test_mapping_survives_proxy_restart(app_settings):
    respx.post(UPSTREAM).mock(return_value=upstream_reply("ok [EMAIL_1]"))
    with TestClient(create_app(app_settings, detector=FakeDetector())) as client:
        client.post(
            "/v1/messages",
            json={
                "model": "m",
                "messages": [{"role": "user", "content": "jean.dupont@example.com"}],
            },
            headers={"x-api-key": "sk-test"},
        )
    # fresh process: new empty vault, same DB
    with TestClient(create_app(app_settings, detector=FakeDetector())) as client:
        resp = client.post(
            "/v1/messages",
            json={"model": "m", "messages": [{"role": "user", "content": "hello"}]},
            headers={"x-api-key": "sk-test"},
        )
    assert resp.json()["content"][0]["text"] == "ok jean.dupont@example.com"
