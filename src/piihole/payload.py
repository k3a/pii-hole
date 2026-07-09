from __future__ import annotations

from collections.abc import Callable

Transform = Callable[[str], str]


def transform_request(body: dict, transform: Transform) -> dict:
    out = dict(body)
    system = out.get("system")
    if isinstance(system, str):
        out["system"] = transform(system)
    elif isinstance(system, list):
        out["system"] = [_block(b, transform) for b in system]
    messages = out.get("messages")
    if isinstance(messages, list):
        out["messages"] = [_message(m, transform) for m in messages]
    return out


def transform_response(body: dict, transform: Transform) -> dict:
    out = dict(body)
    content = out.get("content")
    if isinstance(content, list):
        out["content"] = [_response_block(b, transform) for b in content]
    return out


def _message(message: dict, transform: Transform) -> dict:
    out = dict(message)
    content = out.get("content")
    if isinstance(content, str):
        out["content"] = transform(content)
    elif isinstance(content, list):
        out["content"] = [_block(b, transform) for b in content]
    return out


def _response_block(block: object, transform: Transform) -> object:
    out = _block(block, transform)
    if not isinstance(out, dict):
        return out
    if out.get("type") == "tool_use" and "input" in out:
        out["input"] = _walk_strings(out["input"], transform)
    if out.get("type") == "thinking" and isinstance(out.get("thinking"), str):
        out["thinking"] = transform(out["thinking"])
    return out


def _walk_strings(value: object, transform: Transform) -> object:
    if isinstance(value, str):
        return transform(value)
    if isinstance(value, list):
        return [_walk_strings(v, transform) for v in value]
    if isinstance(value, dict):
        return {k: _walk_strings(v, transform) for k, v in value.items()}
    return value


def _block(block: object, transform: Transform) -> object:
    if not isinstance(block, dict):
        return block
    out = dict(block)
    if isinstance(out.get("text"), str):
        out["text"] = transform(out["text"])
    if out.get("type") == "tool_result":
        content = out.get("content")
        if isinstance(content, str):
            out["content"] = transform(content)
        elif isinstance(content, list):
            out["content"] = [_block(b, transform) for b in content]
    return out
