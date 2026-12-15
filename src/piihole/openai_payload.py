"""Request/response transforms for the OpenAI Responses API (used by Codex CLI)."""
from __future__ import annotations

import json
from collections.abc import Callable

Transform = Callable[[str], str]


def transform_request(body: dict, transform: Transform) -> dict:
    out = dict(body)
    if isinstance(out.get("instructions"), str):
        out["instructions"] = transform(out["instructions"])
    items = out.get("input")
    if isinstance(items, str):
        out["input"] = transform(items)
    elif isinstance(items, list):
        out["input"] = [_request_item(i, transform) for i in items]
    return out


def transform_response(
    body: dict, restore_text: Transform, restore_json: Transform
) -> dict:
    """Restore tokens in a Responses API response object.

    `restore_json` must escape restored values so they stay valid inside a JSON
    string (function call arguments are a JSON document carried in a string).
    """
    out = dict(body)
    output = out.get("output")
    if isinstance(output, list):
        out["output"] = [transform_output_item(i, restore_text, restore_json) for i in output]
    return out


def transform_output_item(
    item: object, restore_text: Transform, restore_json: Transform
) -> object:
    if not isinstance(item, dict):
        return item
    out = dict(item)
    kind = out.get("type")
    if kind == "message":
        out["content"] = _parts(out.get("content"), restore_text)
    elif kind == "function_call" and isinstance(out.get("arguments"), str):
        out["arguments"] = restore_json(out["arguments"])
    elif kind == "custom_tool_call" and isinstance(out.get("input"), str):
        out["input"] = restore_text(out["input"])
    # reasoning items are left untouched: encrypted_content must round-trip as is.
    return out


def _request_item(item: object, transform: Transform) -> object:
    if not isinstance(item, dict):
        return item
    out = dict(item)
    kind = out.get("type")
    if kind in (None, "message"):
        out["content"] = _parts(out.get("content"), transform)
    elif kind == "function_call" and isinstance(out.get("arguments"), str):
        out["arguments"] = _json_string(out["arguments"], transform)
    elif kind == "custom_tool_call" and isinstance(out.get("input"), str):
        out["input"] = transform(out["input"])
    elif kind in ("function_call_output", "custom_tool_call_output"):
        out["output"] = _parts(out.get("output"), transform)
    return out


def _parts(content: object, transform: Transform) -> object:
    if isinstance(content, str):
        return transform(content)
    if isinstance(content, list):
        return [_part(p, transform) for p in content]
    return content


def _part(part: object, transform: Transform) -> object:
    if isinstance(part, dict) and isinstance(part.get("text"), str):
        return {**part, "text": transform(part["text"])}
    return part


def _walk_strings(value: object, transform: Transform) -> object:
    if isinstance(value, str):
        return transform(value)
    if isinstance(value, list):
        return [_walk_strings(v, transform) for v in value]
    if isinstance(value, dict):
        return {k: _walk_strings(v, transform) for k, v in value.items()}
    return value


def _json_string(raw: str, transform: Transform) -> str:
    try:
        parsed = json.loads(raw)
    except ValueError:
        return transform(raw)
    walked = _walk_strings(parsed, transform)
    # keep the original bytes when nothing changed (stable prompt-cache prefix)
    return raw if walked == parsed else json.dumps(walked, ensure_ascii=False)


# ---- Chat Completions API -------------------------------------------------


def transform_chat_request(body: dict, transform: Transform) -> dict:
    out = dict(body)
    messages = out.get("messages")
    if isinstance(messages, list):
        out["messages"] = [_chat_message(m, transform) for m in messages]
    return out


def transform_chat_response(
    body: dict, restore_text: Transform, restore_json: Transform
) -> dict:
    out = dict(body)
    choices = out.get("choices")
    if isinstance(choices, list):
        out["choices"] = [
            {**c, "message": _chat_message(c["message"], restore_text, restore_json)}
            if isinstance(c, dict) and isinstance(c.get("message"), dict)
            else c
            for c in choices
        ]
    return out


def _chat_message(
    message: object, transform: Transform, transform_args: Transform | None = None
) -> object:
    """Transform text with `transform` and JSON-encoded arguments with `transform_args`.

    On requests `transform_args` is None: arguments are parsed and their strings
    transformed. On responses it escapes restored values for a JSON string.
    """
    if not isinstance(message, dict):
        return message
    out = dict(message)
    out["content"] = _parts(out.get("content"), transform)

    def args(call: dict) -> dict:
        if not isinstance(call.get("arguments"), str):
            return call
        raw = call["arguments"]
        new = transform_args(raw) if transform_args else _json_string(raw, transform)
        return {**call, "arguments": new}

    if isinstance(out.get("tool_calls"), list):
        out["tool_calls"] = [
            {**c, "function": args(c["function"])}
            if isinstance(c, dict) and isinstance(c.get("function"), dict)
            else c
            for c in out["tool_calls"]
        ]
    if isinstance(out.get("function_call"), dict):
        out["function_call"] = args(out["function_call"])
    return out
