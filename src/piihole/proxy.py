from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI, Request, Response

from .audit import AuditLog
from .config import Settings
from .mapping import TokenVault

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
    app.state.settings = settings
    app.state.vault = vault
    app.state.audit = audit
    app.state.detector = detector

    @app.get("/health")
    async def health():
        return {"status": "ok", "detector_ready": app.state.detector is not None}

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
