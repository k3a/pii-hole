import json

import httpx
import respx
from fastapi.testclient import TestClient

from piihole.proxy import create_app

from conftest import FakeDetector

UPSTREAM = "https://api.openai.com/v1/responses"


def sse(events: list[dict]) -> bytes:
    return "".join(
        f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events
    ).encode()


def parse(raw: str) -> list[dict]:
    return [
        json.loads(line[6:])
        for line in raw.splitlines()
        if line.startswith("data: ")
    ]


@respx.mock
def test_request_is_anonymized(app_settings):
    route = respx.post(UPSTREAM).mock(
        return_value=httpx.Response(200, json={"output": []})
    )
    body = {
        "model": "gpt-5",
        "instructions": "Be nice to jean.dupont@example.com",
        "input": [
            {"type": "message", "role": "user",
             "content": [{"type": "input_text", "text": "Hi Jean Dupont"}]},
            {"type": "function_call", "call_id": "c1", "name": "sh",
             "arguments": json.dumps({"cmd": "mail jean.dupont@example.com"})},
            {"type": "function_call_output", "call_id": "c1", "output": "Jean Dupont"},
            {"type": "reasoning", "encrypted_content": "Jean Dupont"},
        ],
    }
    app = create_app(app_settings, detector=FakeDetector())
    with TestClient(app) as client:
        resp = client.post("/v1/responses", json=body, headers={"authorization": "Bearer k"})
    assert resp.status_code == 200
    sent = json.loads(route.calls.last.request.content)
    assert "jean.dupont@example.com" not in json.dumps(sent["instructions"])
    assert "Jean Dupont" not in json.dumps(sent["input"][:3])
    assert "jean.dupont@example.com" not in sent["input"][1]["arguments"]
    json.loads(sent["input"][1]["arguments"])  # still valid JSON
    assert sent["input"][3]["encrypted_content"] == "Jean Dupont"
    assert route.calls.last.request.headers["authorization"] == "Bearer k"


@respx.mock
def test_string_input_and_response_restored(app_settings):
    def reply(request):
        sent = json.loads(request.content)
        token = sent["input"].split()[-1]
        return httpx.Response(
            200,
            json={"output": [
                {"type": "message", "role": "assistant",
                 "content": [{"type": "output_text", "text": f"mail {token}"}]},
                {"type": "function_call", "call_id": "c", "name": "sh",
                 "arguments": json.dumps({"cmd": f"echo {token}"})},
            ]},
        )

    respx.post(UPSTREAM).mock(side_effect=reply)
    app = create_app(app_settings, detector=FakeDetector())
    with TestClient(app) as client:
        resp = client.post("/v1/responses", json={"input": "write to jean.dupont@example.com"})
    out = resp.json()["output"]
    assert out[0]["content"][0]["text"] == "mail jean.dupont@example.com"
    assert json.loads(out[1]["arguments"]) == {"cmd": "echo jean.dupont@example.com"}


@respx.mock
def test_stream_restores_split_tokens(app_settings):
    def reply(request):
        sent = json.loads(request.content)
        token = sent["input"].split()[-1]  # e.g. claude@catmail.app
        a, b = token[:4], token[4:]
        text_item = {"type": "message", "content": [{"type": "output_text", "text": f"to {token}"}]}
        events = [
            {"type": "response.created", "response": {"output": []}},
            {"type": "response.output_text.delta", "output_index": 0, "content_index": 0,
             "item_id": "m", "delta": f"to {a}"},
            {"type": "response.output_text.delta", "output_index": 0, "content_index": 0,
             "item_id": "m", "delta": f"{b}!"},
            {"type": "response.output_text.done", "output_index": 0, "content_index": 0,
             "item_id": "m", "text": f"to {token}!"},
            {"type": "response.output_item.done", "output_index": 0, "item": text_item},
            {"type": "response.function_call_arguments.delta", "output_index": 1,
             "delta": '{"to": "' + a},
            {"type": "response.function_call_arguments.delta", "output_index": 1,
             "delta": b + '"}'},
            {"type": "response.function_call_arguments.done", "output_index": 1,
             "arguments": json.dumps({"to": token})},
            {"type": "response.completed",
             "response": {"output": [text_item]}},
        ]
        return httpx.Response(200, content=sse(events),
                              headers={"content-type": "text/event-stream"})

    respx.post(UPSTREAM).mock(side_effect=reply)
    app = create_app(app_settings, detector=FakeDetector())
    with TestClient(app) as client:
        resp = client.post(
            "/v1/responses", json={"stream": True, "input": "write jean.dupont@example.com"}
        )
    events = parse(resp.text)
    assert "[EMAIL_" not in resp.text
    text = "".join(e["delta"] for e in events if e["type"] == "response.output_text.delta")
    assert text == "to jean.dupont@example.com!"
    args = "".join(
        e["delta"] for e in events if e["type"] == "response.function_call_arguments.delta"
    )
    assert json.loads(args) == {"to": "jean.dupont@example.com"}
    done = next(e for e in events if e["type"] == "response.output_text.done")
    assert done["text"] == "to jean.dupont@example.com!"
    completed = events[-1]
    assert completed["response"]["output"][0]["content"][0]["text"] == "to jean.dupont@example.com"


@respx.mock
def test_stream_flushes_unfinished_token_prefix(app_settings):
    events = [
        {"type": "response.output_text.delta", "output_index": 0, "content_index": 0, "delta": "see [EM"},
        {"type": "response.output_text.done", "output_index": 0, "content_index": 0, "text": "see [EM"},
    ]
    respx.post(UPSTREAM).mock(
        return_value=httpx.Response(200, content=sse(events),
                                    headers={"content-type": "text/event-stream"})
    )
    app = create_app(app_settings, detector=FakeDetector())
    with TestClient(app) as client:
        resp = client.post("/v1/responses", json={"stream": True, "input": "x"})
    text = "".join(
        e["delta"] for e in parse(resp.text) if e["type"] == "response.output_text.delta"
    )
    assert text == "see [EM"


@respx.mock
def test_chatgpt_backend_path_and_upstream_error(app_settings):
    respx.post("https://api.openai.com/responses").mock(
        return_value=httpx.Response(401, json={"error": "nope"})
    )
    app = create_app(app_settings, detector=FakeDetector())
    with TestClient(app) as client:
        resp = client.post("/responses", json={"input": "hi"})
    assert resp.status_code == 401


@respx.mock
def test_compressed_body_is_rejected_not_leaked(app_settings):
    route = respx.post(UPSTREAM).mock(return_value=httpx.Response(200, json={}))
    app = create_app(app_settings, detector=FakeDetector())
    with TestClient(app) as client:
        resp = client.post(
            "/v1/responses", content=b"\x28\xb5\x2f\xfd", headers={"content-encoding": "zstd"}
        )
    assert resp.status_code == 415
    assert not route.called


@respx.mock
def test_openai_passthrough_routing(app_settings):
    oa = respx.get("https://api.openai.com/v1/models").mock(return_value=httpx.Response(200, json={}))
    an = respx.get("https://api.anthropic.com/v1/models").mock(return_value=httpx.Response(200, json={}))
    app = create_app(app_settings, detector=FakeDetector())
    with TestClient(app) as client:
        client.get("/v1/models", headers={"authorization": "Bearer k"})
        assert oa.called and not an.called
        client.get("/v1/models", headers={"authorization": "Bearer k", "anthropic-version": "2023-06-01"})
        assert an.called


CHAT = "https://api.openai.com/v1/chat/completions"


@respx.mock
def test_chat_request_anonymized_and_response_restored(app_settings):
    def reply(request):
        sent = json.loads(request.content)
        assert "Jean Dupont" not in json.dumps(sent)
        assert "jean.dupont@example.com" not in json.dumps(sent)
        json.loads(sent["messages"][1]["tool_calls"][0]["function"]["arguments"])
        token = sent["messages"][0]["content"].split()[-1]
        return httpx.Response(200, json={"choices": [{"index": 0, "message": {
            "role": "assistant", "content": f"hi {token}",
            "tool_calls": [{"id": "t", "type": "function", "function": {
                "name": "sh", "arguments": json.dumps({"to": token})}}],
        }}]})

    respx.post(CHAT).mock(side_effect=reply)
    body = {"model": "m", "messages": [
        {"role": "user", "content": "mail jean.dupont@example.com"},
        {"role": "assistant", "content": None, "tool_calls": [{"id": "t", "type": "function",
            "function": {"name": "sh", "arguments": json.dumps({"who": "Jean Dupont"})}}]},
        {"role": "tool", "tool_call_id": "t", "content": [{"type": "text", "text": "Jean Dupont"}]},
    ]}
    app = create_app(app_settings, detector=FakeDetector())
    with TestClient(app) as client:
        resp = client.post("/v1/chat/completions", json=body)
    msg = resp.json()["choices"][0]["message"]
    assert msg["content"] == "hi jean.dupont@example.com"
    assert json.loads(msg["tool_calls"][0]["function"]["arguments"]) == {"to": "jean.dupont@example.com"}


def chat_chunk(delta, finish=None, index=0):
    return {"object": "chat.completion.chunk",
            "choices": [{"index": index, "delta": delta, "finish_reason": finish}]}


@respx.mock
def test_chat_stream_restores_split_tokens_and_flushes_on_finish(app_settings):
    def reply(request):
        token = json.loads(request.content)["messages"][0]["content"].split()[-1]
        a, b = token[:4], token[4:]
        chunks = [
            chat_chunk({"role": "assistant", "content": f"to {a}"}),
            chat_chunk({"content": f"{b} and [EM"}),
            chat_chunk({"tool_calls": [{"index": 0, "id": "t", "function": {
                "name": "sh", "arguments": '{"to": "' + a}}]}),
            chat_chunk({"tool_calls": [{"index": 0, "function": {"arguments": b + '"}'}}]}),
            chat_chunk({}, finish="stop"),
        ]
        raw = "".join(f"data: {json.dumps(c)}\n\n" for c in chunks) + "data: [DONE]\n\n"
        return httpx.Response(200, content=raw.encode(),
                              headers={"content-type": "text/event-stream"})

    respx.post(CHAT).mock(side_effect=reply)
    app = create_app(app_settings, detector=FakeDetector())
    with TestClient(app) as client:
        resp = client.post("/v1/chat/completions", json={
            "stream": True, "messages": [{"role": "user", "content": "mail jean.dupont@example.com"}]})
    assert resp.text.rstrip().endswith("data: [DONE]")
    chunks = [json.loads(l[6:]) for l in resp.text.splitlines()
              if l.startswith("data: ") and l != "data: [DONE]"]
    deltas = [c["choices"][0]["delta"] for c in chunks]
    assert "".join(d.get("content") or "" for d in deltas) == "to jean.dupont@example.com and [EM"
    args = "".join(
        t["function"]["arguments"] for d in deltas for t in d.get("tool_calls", [])
    )
    assert json.loads(args) == {"to": "jean.dupont@example.com"}
    assert "[EMAIL_" not in resp.text
