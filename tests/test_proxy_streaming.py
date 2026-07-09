import json

import httpx
import respx
from fastapi.testclient import TestClient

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
