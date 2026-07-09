from __future__ import annotations

import asyncio
import json
import logging
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
from fastapi import FastAPI, Request, Response
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .audit import AuditLog
from .config import Settings
from .mapping import TokenVault
from .payload import transform_request, transform_response
from .stream import StreamDetokenizer

logger = logging.getLogger("piihole")

DASHBOARD_DIR = Path(__file__).parent / "dashboard"

HOP_HEADERS = {
    "host",
    "content-length",
    "connection",
    "keep-alive",
    "transfer-encoding",
    "accept-encoding",
}

RESPONSE_SKIP_HEADERS = {
    "content-encoding",
    "transfer-encoding",
    "content-length",
    "connection",
}


class SseTransformer:
    def __init__(self, detok: StreamDetokenizer) -> None:
        self._detok = detok
        self._lines: list[str] = []

    def feed_line(self, line: str) -> str:
        if line != "":
            self._lines.append(line)
            return ""
        return self._emit()

    def flush(self) -> str:
        return self._emit() if self._lines else ""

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
            if (
                payload.get("type") == "content_block_delta"
                and payload.get("delta", {}).get("type") == "text_delta"
            ):
                payload["delta"]["text"] = self._detok.feed(payload["delta"]["text"])
            elif payload.get("type") == "content_block_stop":
                rest = self._detok.flush()
                if rest:
                    synthetic = {
                        "type": "content_block_delta",
                        "index": payload.get("index", 0),
                        "delta": {"type": "text_delta", "text": rest},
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
        if app.state.detector is None:
            from .detector import Detector

            app.state.detector = Detector(settings)
        yield
        purge_task.cancel()
        await app.state.client.aclose()
        await audit.close()

    app = FastAPI(lifespan=lifespan)
    app.add_middleware(
        TrustedHostMiddleware,
        allowed_hosts=list(dict.fromkeys([*settings.allowed_hosts, settings.host])),
    )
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

    async def anonymize_incoming(request: Request, request_id: str):
        body = await request.json()
        bypassed = False
        try:
            payload, detections = await asyncio.wait_for(
                asyncio.to_thread(anonymize_body, app.state.detector, vault, body),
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
                request_id, d.entity_type, d.value, d.token, d.lang, "request"
            )
        extra_headers = {"X-Piihole-Bypassed": "true"} if bypassed else {}
        return payload, extra_headers, None

    @app.post("/v1/messages/count_tokens")
    async def count_tokens(request: Request):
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
            headers={
                **{
                    k: v
                    for k, v in upstream.headers.items()
                    if k.lower() not in RESPONSE_SKIP_HEADERS
                },
                **extra_headers,
            },
        )

    @app.post("/v1/messages")
    async def messages(request: Request):
        request_id = uuid.uuid4().hex
        payload, extra_headers, error = await anonymize_incoming(request, request_id)
        if error is not None:
            return error
        if payload.get("stream") is True:
            req = app.state.client.build_request(
                "POST", "/v1/messages", json=payload, headers=forward_headers(request)
            )
            upstream = await app.state.client.send(req, stream=True)
            if upstream.status_code != 200:
                content = await upstream.aread()
                await upstream.aclose()
                return Response(
                    content=content,
                    status_code=upstream.status_code,
                    media_type=upstream.headers.get("content-type"),
                    headers=extra_headers,
                )
            detok = StreamDetokenizer(vault)
            transformer = SseTransformer(detok)

            async def stream():
                try:
                    async for line in upstream.aiter_lines():
                        chunk = transformer.feed_line(line)
                        if chunk:
                            yield chunk
                    tail = transformer.flush()
                    if tail:
                        yield tail
                finally:
                    await upstream.aclose()

            return StreamingResponse(
                stream(),
                status_code=200,
                media_type=upstream.headers.get("content-type", "text/event-stream"),
                headers=extra_headers,
            )
        upstream = await app.state.client.post(
            "/v1/messages", json=payload, headers=forward_headers(request)
        )
        if upstream.status_code == 200:
            data = transform_response(upstream.json(), vault.detokenize)
            return JSONResponse(status_code=200, content=data, headers=extra_headers)
        return Response(
            content=upstream.content,
            status_code=upstream.status_code,
            media_type=upstream.headers.get("content-type"),
            headers=extra_headers,
        )

    @app.api_route(
        "/{path:path}",
        methods=["GET", "POST", "PUT", "DELETE", "PATCH", "OPTIONS"],
    )
    async def passthrough(path: str, request: Request):
        upstream = await app.state.client.request(
            request.method,
            "/" + path,
            content=await request.body(),
            headers=forward_headers(request),
            params=request.query_params.multi_items(),
        )
        return Response(
            content=upstream.content,
            status_code=upstream.status_code,
            headers={
                k: v
                for k, v in upstream.headers.items()
                if k.lower() not in RESPONSE_SKIP_HEADERS
            },
        )

    return app


def forward_headers(request: Request) -> dict[str, str]:
    return {
        k: v for k, v in request.headers.items() if k.lower() not in HOP_HEADERS
    }


def anonymize_body(detector, vault: TokenVault, body: dict):
    detections = []

    def transform(text: str) -> str:
        out, found = detector.anonymize(text, vault)
        detections.extend(found)
        return out

    return transform_request(body, transform), detections
