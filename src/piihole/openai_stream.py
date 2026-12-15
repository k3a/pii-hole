"""SSE detokenizer for the OpenAI Responses API stream (used by Codex CLI)."""
from __future__ import annotations

import json

from .mapping import TokenVault
from .openai_payload import transform_output_item
from .stream import JsonFragmentVault, StreamDetokenizer

# delta event -> (done event, kind, done-event field)
DELTAS = {
    "response.output_text.delta": ("response.output_text.done", "text", "text"),
    "response.function_call_arguments.delta": (
        "response.function_call_arguments.done",
        "args",
        "arguments",
    ),
    "response.custom_tool_call_input.delta": (
        "response.custom_tool_call_input.done",
        "custom",
        "input",
    ),
}
DONES = {done: (delta, kind, field) for delta, (done, kind, field) in DELTAS.items()}
RESPONSE_EVENTS = {
    "response.created",
    "response.in_progress",
    "response.completed",
    "response.incomplete",
    "response.failed",
}


class ResponsesSseTransformer:
    def __init__(self, vault: TokenVault, on_restore=None) -> None:
        self._vault = vault
        self._json_vault = JsonFragmentVault(vault)
        self._on_restore = on_restore
        # key -> (delta event type, detokenizer, event template)
        self._detoks: dict[tuple, tuple[str, StreamDetokenizer, dict]] = {}
        self._lines: list[str] = []

    def feed_line(self, line: str) -> str:
        if line != "":
            self._lines.append(line)
            return ""
        return self._emit()

    def flush(self) -> str:
        return self._emit() if self._lines else ""

    # full texts are restored silently: the same values were already reported
    # (and audited) through the deltas.
    def _restore_text(self, text: str) -> str:
        return self._vault.detokenize(text)

    def _restore_json(self, text: str) -> str:
        return self._json_vault.detokenize(text)

    def _flush_key(self, key: tuple) -> str:
        entry = self._detoks.pop(key, None)
        if entry is None:
            return ""
        delta_type, detok, template = entry
        rest = detok.flush()
        if not rest:
            return ""
        event = {**template, "type": delta_type, "delta": rest}
        return f"event: {delta_type}\ndata: {json.dumps(event)}\n\n"

    def _flush_output_index(self, output_index: object) -> str:
        return "".join(
            self._flush_key(key)
            for key in [k for k in self._detoks if k[1] == output_index]
        )

    def _emit(self) -> str:
        block, self._lines = self._lines, []
        if not block:
            return "\n"
        prefix = ""
        out = []
        for line in block:
            if not line.startswith("data: "):
                out.append(line)
                continue
            try:
                payload = json.loads(line[6:])
            except json.JSONDecodeError:
                out.append(line)
                continue
            if isinstance(payload, dict):
                prefix += self._event(payload)
            out.append("data: " + json.dumps(payload))
        return prefix + "\n".join(out) + "\n\n"

    def _key(self, payload: dict, kind: str) -> tuple:
        key = (kind, payload.get("output_index", 0))
        if kind == "text":
            key += (payload.get("content_index", 0),)
        return key

    def _event(self, payload: dict) -> str:
        """Detokenize `payload` in place; return events to emit before it."""
        kind_type = payload.get("type")
        prefix = ""
        if kind_type in DELTAS and isinstance(payload.get("delta"), str):
            _, kind, _ = DELTAS[kind_type]
            key = self._key(payload, kind)
            entry = self._detoks.get(key)
            if entry is None:
                source = self._json_vault if kind == "args" else self._vault
                template = {
                    k: v
                    for k, v in payload.items()
                    if k in ("item_id", "output_index", "content_index")
                }
                entry = (kind_type, StreamDetokenizer(source, self._on_restore), template)
                self._detoks[key] = entry
            payload["delta"] = entry[1].feed(payload["delta"])
        elif kind_type in DONES:
            _, kind, field = DONES[kind_type]
            prefix = self._flush_key(self._key(payload, kind))
            if isinstance(payload.get(field), str):
                restore = self._restore_json if kind == "args" else self._restore_text
                payload[field] = restore(payload[field])
        elif kind_type == "response.content_part.done":
            part = payload.get("part")
            if isinstance(part, dict) and isinstance(part.get("text"), str):
                part["text"] = self._restore_text(part["text"])
        elif kind_type in ("response.output_item.added", "response.output_item.done"):
            if kind_type.endswith(".done"):
                prefix = self._flush_output_index(payload.get("output_index", 0))
            payload["item"] = transform_output_item(
                payload.get("item"), self._restore_text, self._restore_json
            )
        elif kind_type in RESPONSE_EVENTS and isinstance(payload.get("response"), dict):
            if kind_type != "response.created" and kind_type != "response.in_progress":
                prefix = "".join(self._flush_key(k) for k in list(self._detoks))
            response = dict(payload["response"])
            output = response.get("output")
            if isinstance(output, list):
                response["output"] = [
                    transform_output_item(i, self._restore_text, self._restore_json)
                    for i in output
                ]
            payload["response"] = response
        return prefix


class ChatSseTransformer:
    """SSE detokenizer for Chat Completions streams (`data: {choices: [...]}`)."""

    def __init__(self, vault: TokenVault, on_restore=None) -> None:
        self._vault = vault
        self._json_vault = JsonFragmentVault(vault)
        self._on_restore = on_restore
        # (choice index, kind[, tool index]) -> detokenizer
        self._detoks: dict[tuple, StreamDetokenizer] = {}
        self._lines: list[str] = []

    def feed_line(self, line: str) -> str:
        if line != "":
            self._lines.append(line)
            return ""
        return self._emit()

    def flush(self) -> str:
        return self._emit() if self._lines else ""

    def _detok(self, key: tuple) -> StreamDetokenizer:
        detok = self._detoks.get(key)
        if detok is None:
            source = self._vault if key[1] == "content" else self._json_vault
            detok = self._detoks[key] = StreamDetokenizer(source, self._on_restore)
        return detok

    def _rest(self, choice: int) -> dict:
        """Pop pending text of `choice` as a delta."""
        delta: dict = {}
        for key in [k for k in self._detoks if k[0] == choice]:
            rest = self._detoks.pop(key).flush()
            if not rest:
                continue
            if key[1] == "content":
                delta["content"] = rest
            elif key[1] == "tool":
                delta.setdefault("tool_calls", []).append(
                    {"index": key[2], "function": {"arguments": rest}}
                )
            else:
                delta["function_call"] = {"arguments": rest}
        return delta

    def _emit(self) -> str:
        block, self._lines = self._lines, []
        if not block:
            return "\n"
        prefix = ""
        out = []
        for line in block:
            if line == "data: [DONE]":
                for choice in sorted({k[0] for k in self._detoks}):
                    delta = self._rest(choice)
                    if delta:
                        chunk = {
                            "object": "chat.completion.chunk",
                            "choices": [{"index": choice, "delta": delta}],
                        }
                        prefix += f"data: {json.dumps(chunk)}\n\n"
                out.append(line)
                continue
            if not line.startswith("data: "):
                out.append(line)
                continue
            try:
                payload = json.loads(line[6:])
            except json.JSONDecodeError:
                out.append(line)
                continue
            if isinstance(payload, dict):
                self._chunk(payload)
            out.append("data: " + json.dumps(payload))
        return prefix + "\n".join(out) + "\n\n"

    def _chunk(self, payload: dict) -> None:
        for choice in payload.get("choices") or []:
            if not isinstance(choice, dict):
                continue
            index = choice.get("index", 0)
            delta = choice.get("delta")
            if isinstance(delta, dict):
                self._delta(index, delta)
            if choice.get("finish_reason"):
                rest = self._rest(index)
                if isinstance(delta, dict):
                    self._merge(delta, rest)
                elif rest:
                    choice["delta"] = rest

    def _delta(self, index: int, delta: dict) -> None:
        if isinstance(delta.get("content"), str):
            delta["content"] = self._detok((index, "content")).feed(delta["content"])
        for call in delta.get("tool_calls") or []:
            fn = call.get("function") if isinstance(call, dict) else None
            if isinstance(fn, dict) and isinstance(fn.get("arguments"), str):
                key = (index, "tool", call.get("index", 0))
                fn["arguments"] = self._detok(key).feed(fn["arguments"])
        fn = delta.get("function_call")
        if isinstance(fn, dict) and isinstance(fn.get("arguments"), str):
            fn["arguments"] = self._detok((index, "fn")).feed(fn["arguments"])

    @staticmethod
    def _merge(delta: dict, rest: dict) -> None:
        if "content" in rest:
            delta["content"] = (delta.get("content") or "") + rest["content"]
        if "function_call" in rest:
            fn = delta.setdefault("function_call", {})
            fn["arguments"] = fn.get("arguments", "") + rest["function_call"]["arguments"]
        for call in rest.get("tool_calls", []):
            calls = delta.setdefault("tool_calls", [])
            existing = next((c for c in calls if c.get("index", 0) == call["index"]), None)
            if existing is None:
                calls.append(call)
            else:
                fn = existing.setdefault("function", {})
                fn["arguments"] = fn.get("arguments", "") + call["function"]["arguments"]
