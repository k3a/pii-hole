from piihole.payload import transform_request, transform_response

UPPER = str.upper


def test_transform_request_string_content_and_system():
    body = {
        "model": "claude-sonnet-5",
        "system": "be nice",
        "messages": [{"role": "user", "content": "hello"}],
    }
    out = transform_request(body, UPPER)
    assert out["system"] == "BE NICE"
    assert out["messages"][0]["content"] == "HELLO"
    assert body["messages"][0]["content"] == "hello"


def test_transform_request_blocks_and_tool_results():
    body = {
        "system": [{"type": "text", "text": "sys"}],
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": "hi"},
                    {
                        "type": "tool_result",
                        "tool_use_id": "t1",
                        "content": [{"type": "text", "text": "result"}],
                    },
                    {
                        "type": "tool_result",
                        "tool_use_id": "t2",
                        "content": "raw result",
                    },
                ],
            }
        ],
    }
    out = transform_request(body, UPPER)
    assert out["system"][0]["text"] == "SYS"
    blocks = out["messages"][0]["content"]
    assert blocks[0]["text"] == "HI"
    assert blocks[1]["content"][0]["text"] == "RESULT"
    assert blocks[2]["content"] == "RAW RESULT"


def test_transform_request_leaves_non_text_untouched():
    body = {
        "messages": [
            {
                "role": "assistant",
                "content": [{"type": "tool_use", "id": "t1", "name": "x", "input": {"a": 1}}],
            }
        ]
    }
    out = transform_request(body, UPPER)
    assert out["messages"][0]["content"][0]["input"] == {"a": 1}


def test_transform_response():
    body = {
        "content": [
            {"type": "text", "text": "hello"},
            {"type": "tool_use", "id": "t1", "name": "x", "input": {}},
        ]
    }
    out = transform_response(body, UPPER)
    assert out["content"][0]["text"] == "HELLO"
    assert out["content"][1]["name"] == "x"
    assert body["content"][0]["text"] == "hello"
