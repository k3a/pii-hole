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
