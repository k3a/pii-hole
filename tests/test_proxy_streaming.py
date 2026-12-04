import json

import httpx
import respx
from fastapi.testclient import TestClient

from piihole.masking import mask_value
from piihole.proxy import create_app

from conftest import FakeDetector

UPSTREAM = "https://api.anthropic.com/v1/messages"


def sse(events: list[tuple[str, dict]]) -> bytes:
    out = ""
    for name, payload in events:
        out += f"event: {name}\ndata: {json.dumps(payload)}\n\n"
    return out.encode()


def delta(text: str, index: int = 0) -> tuple[str, dict]:
    return (
        "content_block_delta",
        {
            "type": "content_block_delta",
            "index": index,
            "delta": {"type": "text_delta", "text": text},
        },
    )


STREAM_BODY = sse(
    [
        ("message_start", {"type": "message_start", "message": {"id": "msg_1"}}),
        ("content_block_start", {"type": "content_block_start", "index": 0}),
        delta("Réponse pour [EM"),
        delta("AIL_1] et [PERSON_1]"),
        ("content_block_stop", {"type": "content_block_stop", "index": 0}),
        ("message_stop", {"type": "message_stop"}),
    ]
)


def collect_text_deltas(raw: str) -> str:
    text = ""
    for line in raw.splitlines():
        if not line.startswith("data: "):
            continue
        payload = json.loads(line[6:])
        if payload.get("type") == "content_block_delta":
            text += payload["delta"]["text"]
    return text


def parse_sse(raw: str) -> list[tuple[str | None, dict]]:
    events = []
    for chunk in raw.split("\n\n"):
        lines = [l for l in chunk.split("\n") if l]
        if not lines:
            continue
        name = None
        payload = None
        for line in lines:
            if line.startswith("event: "):
                name = line[7:]
            elif line.startswith("data: "):
                payload = json.loads(line[6:])
        if payload is not None:
            events.append((name, payload))
    return events


@respx.mock
def test_streaming_detokenizes_across_chunks(app_settings):
    def upstream_side_effect(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        if body.get("stream") is True:
            return httpx.Response(
                200,
                content=STREAM_BODY,
                headers={"content-type": "text/event-stream"},
            )
        return httpx.Response(
            200,
            json={
                "id": "msg_0",
                "type": "message",
                "role": "assistant",
                "content": [{"type": "text", "text": "ok"}],
            },
        )

    respx.post(UPSTREAM).mock(side_effect=upstream_side_effect)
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
        resp = client.post(
            "/v1/messages",
            json={
                "model": "claude-sonnet-5",
                "stream": True,
                "messages": [{"role": "user", "content": "continue"}],
            },
        )
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/event-stream")
    assert collect_text_deltas(resp.text) == (
        "Réponse pour jean.dupont@example.com et Jean Dupont"
    )


def prime_vault_then_stream(app_settings, stream_body: bytes) -> str:
    def upstream_side_effect(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        if body.get("stream") is True:
            return httpx.Response(
                200,
                content=stream_body,
                headers={"content-type": "text/event-stream"},
            )
        return httpx.Response(
            200,
            json={
                "id": "msg_0",
                "type": "message",
                "role": "assistant",
                "content": [{"type": "text", "text": "ok"}],
            },
        )

    respx.post(UPSTREAM).mock(side_effect=upstream_side_effect)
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
        resp = client.post(
            "/v1/messages",
            json={
                "model": "claude-sonnet-5",
                "stream": True,
                "messages": [{"role": "user", "content": "continue"}],
            },
        )
    assert resp.status_code == 200
    return resp.text


def collect_delta_field(raw: str, field: str) -> str:
    text = ""
    for _, payload in parse_sse(raw):
        if payload.get("type") == "content_block_delta" and field in payload.get(
            "delta", {}
        ):
            text += payload["delta"][field]
    return text


@respx.mock
def test_streaming_records_response_restorations(app_settings):
    prime_vault_then_stream(app_settings, STREAM_BODY)
    import asyncio

    from piihole.audit import AuditLog

    async def read():
        log = AuditLog(app_settings.db_path, 30)
        await log.open()
        rows = await log.recent()
        await log.close()
        return rows

    rows = asyncio.run(read())
    responses = [r for r in rows if r["direction"] == "response"]
    assert {(r["entity_type"], r["value"], r["token"]) for r in responses} == {
        ("EMAIL_ADDRESS", mask_value("jean.dupont@example.com"), "[EMAIL_1]"),
        ("PERSON", mask_value("Jean Dupont"), "[PERSON_1]"),
    }


@respx.mock
def test_streaming_detokenizes_input_json_delta_split_across_chunks(app_settings):
    body = sse(
        [
            ("message_start", {"type": "message_start", "message": {"id": "msg_1"}}),
            (
                "content_block_start",
                {
                    "type": "content_block_start",
                    "index": 0,
                    "content_block": {
                        "type": "tool_use",
                        "id": "toolu_1",
                        "name": "send_email",
                        "input": {},
                    },
                },
            ),
            (
                "content_block_delta",
                {
                    "type": "content_block_delta",
                    "index": 0,
                    "delta": {"type": "input_json_delta", "partial_json": '{"to": "[EM'},
                },
            ),
            (
                "content_block_delta",
                {
                    "type": "content_block_delta",
                    "index": 0,
                    "delta": {"type": "input_json_delta", "partial_json": 'AIL_1]"}'},
                },
            ),
            ("content_block_stop", {"type": "content_block_stop", "index": 0}),
            ("message_stop", {"type": "message_stop"}),
        ]
    )
    raw = prime_vault_then_stream(app_settings, body)
    joined = collect_delta_field(raw, "partial_json")
    assert json.loads(joined) == {"to": "jean.dupont@example.com"}


@respx.mock
def test_streaming_leaves_thinking_delta_untouched(app_settings):
    body = sse(
        [
            (
                "content_block_start",
                {
                    "type": "content_block_start",
                    "index": 0,
                    "content_block": {"type": "thinking", "thinking": ""},
                },
            ),
            (
                "content_block_delta",
                {
                    "type": "content_block_delta",
                    "index": 0,
                    "delta": {"type": "thinking_delta", "thinking": "plan pour [PERS"},
                },
            ),
            (
                "content_block_delta",
                {
                    "type": "content_block_delta",
                    "index": 0,
                    "delta": {"type": "thinking_delta", "thinking": "ON_1] demain"},
                },
            ),
            ("content_block_stop", {"type": "content_block_stop", "index": 0}),
        ]
    )
    raw = prime_vault_then_stream(app_settings, body)
    assert collect_delta_field(raw, "thinking") == "plan pour [PERSON_1] demain"


@respx.mock
def test_streaming_buffers_do_not_cross_between_blocks(app_settings):
    body = sse(
        [
            ("content_block_start", {"type": "content_block_start", "index": 0}),
            delta("texte [PERS", index=0),
            ("content_block_stop", {"type": "content_block_stop", "index": 0}),
            (
                "content_block_start",
                {
                    "type": "content_block_start",
                    "index": 1,
                    "content_block": {"type": "tool_use", "id": "t", "name": "n", "input": {}},
                },
            ),
            (
                "content_block_delta",
                {
                    "type": "content_block_delta",
                    "index": 1,
                    "delta": {"type": "input_json_delta", "partial_json": '{"a": "ON_1]"}'},
                },
            ),
            ("content_block_stop", {"type": "content_block_stop", "index": 1}),
        ]
    )
    raw = prime_vault_then_stream(app_settings, body)
    assert collect_delta_field(raw, "text") == "texte [PERS"
    assert collect_delta_field(raw, "partial_json") == '{"a": "ON_1]"}'


@respx.mock
def test_streaming_relays_upstream_headers(app_settings):
    respx.post(UPSTREAM).mock(
        return_value=httpx.Response(
            200,
            content=sse([("message_stop", {"type": "message_stop"})]),
            headers={
                "content-type": "text/event-stream",
                "request-id": "req_stream_1",
                "anthropic-ratelimit-tokens-remaining": "12345",
            },
        )
    )
    app = create_app(app_settings, detector=FakeDetector())
    with TestClient(app) as client:
        resp = client.post(
            "/v1/messages",
            json={
                "model": "claude-sonnet-5",
                "stream": True,
                "messages": [{"role": "user", "content": "x"}],
            },
        )
    assert resp.status_code == 200
    assert resp.headers["request-id"] == "req_stream_1"
    assert resp.headers["anthropic-ratelimit-tokens-remaining"] == "12345"


@respx.mock
def test_streaming_flushes_pending_before_block_stop(app_settings):
    body = sse(
        [
            delta("fin [PERS"),
            ("content_block_stop", {"type": "content_block_stop", "index": 0}),
        ]
    )
    respx.post(UPSTREAM).mock(
        return_value=httpx.Response(
            200, content=body, headers={"content-type": "text/event-stream"}
        )
    )
    app = create_app(app_settings, detector=FakeDetector())
    with TestClient(app) as client:
        resp = client.post(
            "/v1/messages",
            json={
                "model": "claude-sonnet-5",
                "stream": True,
                "messages": [{"role": "user", "content": "x"}],
            },
        )
    assert collect_text_deltas(resp.text) == "fin [PERS"
    assert "content_block_stop" in resp.text

    events = parse_sse(resp.text)
    stop_index = next(
        i for i, (_, payload) in enumerate(events) if payload.get("type") == "content_block_stop"
    )
    stop_name, _ = events[stop_index]
    assert stop_name == "content_block_stop"

    delta_texts = [
        payload["delta"]["text"]
        for name, payload in events[:stop_index]
        if payload.get("type") == "content_block_delta"
    ]
    assert "".join(delta_texts) == "fin [PERS"

    for name, payload in events:
        if name is not None:
            assert name == payload.get("type")
