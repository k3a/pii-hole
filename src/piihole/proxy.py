from __future__ import annotations

import asyncio
import ipaddress
import json
import logging
import re
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
from fastapi import FastAPI, Request, Response
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .audit import AuditLog
from .config import Settings
from . import openai_payload
from .mapping import TokenVault
from .openai_stream import ChatSseTransformer, ResponsesSseTransformer
from .payload import transform_request, transform_response
from .stream import JsonFragmentVault, StreamDetokenizer

logger = logging.getLogger("piihole")

class SourceIPMiddleware:
    """Reject requests whose TCP peer address is outside the allowed CIDRs.

    Uses the socket peer address only; X-Forwarded-For is never trusted since
    any client can forge it.
    """

    def __init__(self, app, cidrs: tuple[str, ...]) -> None:
        self.app = app
        self.networks = [ipaddress.ip_network(c, strict=False) for c in cidrs]

    def _allowed(self, host: str | None) -> bool:
        try:
            addr = ipaddress.ip_address(host or "")
        except ValueError:
            return False
        if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped:
            addr = addr.ipv4_mapped
        return any(addr in net for net in self.networks)

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return
        client = scope.get("client")
        host = client[0] if client else None
        if self._allowed(host):
            await self.app(scope, receive, send)
            return
        logger.warning("rejected request from %s: outside PIIHOLE_ALLOWED_CIDRS", host)
        if scope["type"] == "http":
            await JSONResponse(
                status_code=403,
                content={
                    "error": {
                        "type": "piihole_forbidden_source",
                        "message": "source IP not allowed",
                    }
                },
            )(scope, receive, send)
        else:
            await send({"type": "websocket.close", "code": 1008})


DASHBOARD_DIR = Path(__file__).parent / "dashboard"

HOP_HEADERS = {
    "host",
    "content-length",
    "connection",
    "keep-alive",
    "transfer-encoding",
    "accept-encoding",
}

# FastAPI has no wildcard, so list every HTTP method the passthrough must relay.
ALL_METHODS = ["GET", "HEAD", "POST", "PUT", "DELETE", "PATCH", "OPTIONS", "TRACE", "CONNECT"]

RESPONSE_SKIP_HEADERS = {
    "content-encoding",
    "transfer-encoding",
    "content-length",
    "connection",
}


# Paths only the OpenAI API serves; everything else defaults to the Anthropic upstream.
OPENAI_PATH_RE = re.compile(
    r"^(v1/)?(responses|chat/completions|completions|embeddings|images|audio|moderations)(/|$)"
)
OPENAI_MODELS_RE = re.compile(r"^(v1/)?models(/|$)")


def is_openai_request(path: str, headers) -> bool:
    path = path.lstrip("/")
    if OPENAI_PATH_RE.match(path):
        return True
    # /models exists on both APIs: Anthropic clients always send anthropic-version.
    return bool(
        OPENAI_MODELS_RE.match(path)
        and "authorization" in headers
        and "anthropic-version" not in headers
        and "x-api-key" not in headers
    )


DELTA_FIELDS = {
    "text_delta": "text",
    "input_json_delta": "partial_json",
}


class SseTransformer:
    def __init__(self, vault: TokenVault, on_restore=None) -> None:
        self._vault = vault
        self._on_restore = on_restore
        self._detoks: dict[int, tuple[str, StreamDetokenizer]] = {}
        self._lines: list[str] = []

    def feed_line(self, line: str) -> str:
        if line != "":
            self._lines.append(line)
            return ""
        return self._emit()

    def flush(self) -> str:
        return self._emit() if self._lines else ""

    def _detok_for(self, index: int, delta_type: str) -> StreamDetokenizer:
        entry = self._detoks.get(index)
        if entry is None or entry[0] != delta_type:
            source = (
                JsonFragmentVault(self._vault)
                if delta_type == "input_json_delta"
                else self._vault
            )
            entry = (delta_type, StreamDetokenizer(source, self._on_restore))
            self._detoks[index] = entry
        return entry[1]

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
            delta_type = payload.get("delta", {}).get("type")
            if (
                payload.get("type") == "content_block_delta"
                and delta_type in DELTA_FIELDS
            ):
                field = DELTA_FIELDS[delta_type]
                detok = self._detok_for(payload.get("index", 0), delta_type)
                payload["delta"][field] = detok.feed(payload["delta"][field])
            elif payload.get("type") == "content_block_stop":
                index = payload.get("index", 0)
                entry = self._detoks.pop(index, None)
                if entry is not None:
                    pending_type, detok = entry
                    rest = detok.flush()
                    if rest:
                        synthetic = {
                            "type": "content_block_delta",
                            "index": index,
                            "delta": {
                                "type": pending_type,
                                DELTA_FIELDS[pending_type]: rest,
                            },
                        }
                        prefix = (
                            "event: content_block_delta\ndata: "
                            + json.dumps(synthetic)
                            + "\n\n"
                        )
            out.append("data: " + json.dumps(payload))
        return prefix + "\n".join(out) + "\n\n"


def create_app(
    settings: Settings,
    detector=None,
    vault: TokenVault | None = None,
) -> FastAPI:
    vault = vault or TokenVault()
    audit = AuditLog(settings.db_path, settings.retention_days)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        await audit.open()
        await audit.purge()

        async def purge_daily():
            while True:
                await asyncio.sleep(86400)
                await audit.purge()

        purge_task = asyncio.create_task(purge_daily())
        app.state.client = httpx.AsyncClient(
            base_url=settings.upstream,
            timeout=httpx.Timeout(600.0, connect=10.0),
        )
        app.state.openai_client = httpx.AsyncClient(
            base_url=settings.openai_upstream,
            timeout=httpx.Timeout(600.0, connect=10.0),
        )
        if app.state.detector is None:
            from .detector import Detector

            app.state.detector = Detector(settings)
        yield
        purge_task.cancel()
        await app.state.client.aclose()
        await app.state.openai_client.aclose()
        await audit.close()

    app = FastAPI(lifespan=lifespan)
    app.add_middleware(
        TrustedHostMiddleware,
        allowed_hosts=list(dict.fromkeys([*settings.allowed_hosts, settings.host])),
    )
    if settings.allowed_cidrs:
        for cidr in settings.allowed_cidrs:  # fail at startup, not on first request
            ipaddress.ip_network(cidr, strict=False)
        # added last so it is the outermost middleware and runs first
        app.add_middleware(SourceIPMiddleware, cidrs=settings.allowed_cidrs)
    app.state.settings = settings
    app.state.vault = vault
    app.state.audit = audit
    app.state.detector = detector

    @app.get("/health")
    async def health():
        return {"status": "ok", "detector_ready": app.state.detector is not None}

    @app.get("/dashboard")
    async def dashboard():
        return FileResponse(DASHBOARD_DIR / "index.html")

    @app.get("/api/stats")
    async def api_stats():
        return await audit.stats()

    @app.get("/api/events")
    async def api_events(limit: int = 50, offset: int = 0):
        return await audit.recent(limit=min(limit, 200), offset=offset)

    @app.exception_handler(httpx.RequestError)
    async def upstream_error(request: Request, exc: httpx.RequestError):
        logger.warning("upstream request failed: %r", exc)
        return JSONResponse(
            status_code=502,
            content={
                "error": {
                    "type": "piihole_upstream_error",
                    "message": f"Upstream request failed: {type(exc).__name__}",
                }
            },
        )

    async def has_json_object_body(request: Request) -> bool:
        try:
            return isinstance(await request.json(), dict)
        except ValueError:
            return False

    async def anonymize_incoming(
        request: Request, request_id: str, request_transform=transform_request
    ):
        body = await request.json()
        bypassed = False
        try:
            payload, detections = await asyncio.wait_for(
                asyncio.to_thread(
                    anonymize_body, app.state.detector, vault, body, request_transform
                ),
                timeout=settings.detection_timeout,
            )
        except Exception as exc:
            if settings.strict:
                return None, None, JSONResponse(
                    status_code=503,
                    content={
                        "error": {
                            "type": "piihole_detection_error",
                            "message": f"PII detection failed: {exc!r}",
                        }
                    },
                )
            await audit.record_failure(request_id, repr(exc))
            logger.warning(
                "PII detection failed (%s), forwarding request %s upstream in clear",
                type(exc).__name__,
                request_id,
            )
            payload, detections, bypassed = body, [], True
        for d in detections:
            await audit.record(
                request_id, d.entity_type, d.value, d.token, d.rule, "request"
            )
        extra_headers = {"X-Piihole-Bypassed": "true"} if bypassed else {}
        return payload, extra_headers, None

    async def record_restorations(
        request_id: str, restored: list[tuple[str, str]]
    ) -> None:
        for token, value in restored:
            await audit.record(
                request_id,
                vault.entity_type(token) or "UNKNOWN",
                value,
                token,
                vault.rule(token),
                "response",
            )
        restored.clear()

    @app.post("/v1/messages/count_tokens")
    async def count_tokens(request: Request):
        if not await has_json_object_body(request):
            return await forward(request.url.path, request)
        request_id = uuid.uuid4().hex
        payload, extra_headers, error = await anonymize_incoming(request, request_id)
        if error is not None:
            return error
        upstream = await app.state.client.post(
            "/v1/messages/count_tokens",
            json=payload,
            headers=forward_headers(request),
        )
        return Response(
            content=upstream.content,
            status_code=upstream.status_code,
            headers=relay_headers(upstream, extra_headers),
        )

    async def proxy_llm(
        request: Request,
        path: str,
        client: httpx.AsyncClient,
        request_transform,
        restore_json,
        new_sse,
    ):
        """Anonymize a JSON LLM request, relay it, and restore tokens in the reply."""
        if request.headers.get("content-encoding", "identity").lower() != "identity":
            # cannot inspect a compressed body, and forwarding it would leak it in clear
            return JSONResponse(
                status_code=415,
                content={
                    "error": {
                        "type": "piihole_unsupported_encoding",
                        "message": "compressed request bodies are not supported",
                    }
                },
            )
        if not await has_json_object_body(request):
            return await forward(request.url.path, request)
        request_id = uuid.uuid4().hex
        payload, extra_headers, error = await anonymize_incoming(
            request, request_id, request_transform
        )
        if error is not None:
            return error
        if payload.get("stream") is True:
            req = client.build_request(
                "POST", path, json=payload, headers=forward_headers(request)
            )
            upstream = await client.send(req, stream=True)
            if upstream.status_code != 200:
                content = await upstream.aread()
                await upstream.aclose()
                return Response(
                    content=content,
                    status_code=upstream.status_code,
                    media_type=upstream.headers.get("content-type"),
                    headers=relay_headers(upstream, extra_headers),
                )
            restored: list[tuple[str, str]] = []
            transformer = new_sse(lambda token, value: restored.append((token, value)))

            async def stream():
                try:
                    async for line in upstream.aiter_lines():
                        chunk = transformer.feed_line(line)
                        await record_restorations(request_id, restored)
                        if chunk:
                            yield chunk
                    tail = transformer.flush()
                    await record_restorations(request_id, restored)
                    if tail:
                        yield tail
                finally:
                    await upstream.aclose()

            return StreamingResponse(
                stream(),
                status_code=200,
                media_type=upstream.headers.get("content-type", "text/event-stream"),
                headers=relay_headers(upstream, extra_headers),
            )
        upstream = await client.post(
            path, json=payload, headers=forward_headers(request)
        )
        if upstream.status_code == 200:
            restored: list[tuple[str, str]] = []
            data = restore_json(
                upstream.json(),
                lambda token, value: restored.append((token, value)),
            )
            await record_restorations(request_id, restored)
            return JSONResponse(
                status_code=200,
                content=data,
                headers=relay_headers(upstream, extra_headers),
            )
        return Response(
            content=upstream.content,
            status_code=upstream.status_code,
            media_type=upstream.headers.get("content-type"),
            headers=relay_headers(upstream, extra_headers),
        )

    @app.post("/v1/messages")
    async def messages(request: Request):
        return await proxy_llm(
            request,
            "/v1/messages",
            app.state.client,
            transform_request,
            lambda data, on_restore: transform_response(
                data, lambda text: vault.detokenize(text, on_restore)
            ),
            lambda on_restore: SseTransformer(vault, on_restore),
        )

    def restore_responses(data: dict, on_restore) -> dict:
        json_vault = JsonFragmentVault(vault)
        return openai_payload.transform_response(
            data,
            lambda text: vault.detokenize(text, on_restore),
            lambda text: json_vault.detokenize(text, on_restore),
        )

    # Codex CLI: base_url = ".../v1" (API key) or the ChatGPT backend root (no /v1).
    @app.post("/v1/responses")
    @app.post("/responses")
    async def responses(request: Request):
        return await proxy_llm(
            request,
            request.url.path,
            app.state.openai_client,
            openai_payload.transform_request,
            restore_responses,
            lambda on_restore: ResponsesSseTransformer(vault, on_restore),
        )

    def restore_chat(data: dict, on_restore) -> dict:
        json_vault = JsonFragmentVault(vault)
        return openai_payload.transform_chat_response(
            data,
            lambda text: vault.detokenize(text, on_restore),
            lambda text: json_vault.detokenize(text, on_restore),
        )

    @app.post("/v1/chat/completions")
    @app.post("/chat/completions")
    async def chat_completions(request: Request):
        return await proxy_llm(
            request,
            request.url.path,
            app.state.openai_client,
            openai_payload.transform_chat_request,
            restore_chat,
            lambda on_restore: ChatSseTransformer(vault, on_restore),
        )

    @app.api_route(
        "/{path:path}",
        methods=ALL_METHODS,
    )
    async def passthrough(path: str, request: Request):
        return await forward(path, request)

    async def forward(path: str, request: Request):
        path = path.lstrip("/")
        client = (
            app.state.openai_client
            if is_openai_request(path, request.headers)
            else app.state.client
        )
        upstream = await client.request(
            request.method,
            "/" + path,
            content=await request.body(),
            headers=forward_headers(request),
            params=request.query_params.multi_items(),
        )
        return Response(
            content=upstream.content,
            status_code=upstream.status_code,
            headers=relay_headers(upstream),
        )

    return app


def forward_headers(request: Request) -> dict[str, str]:
    return {
        k: v for k, v in request.headers.items() if k.lower() not in HOP_HEADERS
    }


def relay_headers(
    upstream: httpx.Response, extra: dict[str, str] | None = None
) -> dict[str, str]:
    headers = {
        k: v
        for k, v in upstream.headers.items()
        if k.lower() not in RESPONSE_SKIP_HEADERS
    }
    headers.update(extra or {})
    return headers


def anonymize_body(
    detector, vault: TokenVault, body: dict, request_transform=transform_request
):
    detections = []

    def transform(text: str) -> str:
        out, found = detector.anonymize(text, vault)
        detections.extend(found)
        return out

    return request_transform(body, transform), detections
