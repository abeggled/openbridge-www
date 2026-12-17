"""Receives the opt-in telemetry pings of open bridge server installations.

Behind Caddy, which does not pass the sender's address on. Nothing about a
request is logged, and a rejected one is not echoed back.
"""

from __future__ import annotations

import json
import os
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

import jsonschema
from fastapi import FastAPI, HTTPException, Request, Response

from app.store import PING_INTERVAL_SECONDS, Store, TooManyRequests

MAX_BODY_BYTES = 4096
SCHEMA = json.loads((Path(__file__).parent.parent / "ping.schema.json").read_text(encoding="utf-8"))
VALIDATOR = jsonschema.Draft202012Validator(SCHEMA)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    app.state.store = Store(os.environ.get("TELEMETRY_DB", "/data/telemetry.db"))
    yield
    app.state.store.close()


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


async def _read_ping(request: Request) -> dict:
    body = b""
    async for chunk in request.stream():
        body += chunk
        if len(body) > MAX_BODY_BYTES:
            raise HTTPException(413, "Payload too large")
    try:
        payload = json.loads(body)
        valid = VALIDATOR.is_valid(payload)
    except (ValueError, RecursionError):
        valid = False
    if not valid:
        raise HTTPException(422, "Payload does not match the schema")
    return payload


@app.post("/v1/ping", status_code=204)
async def ping(request: Request) -> Response:
    payload = await _read_ping(request)
    try:
        request.app.state.store.ping(payload, int(time.time()))
    except TooManyRequests:
        raise HTTPException(429, "Too many requests", headers={"Retry-After": str(PING_INTERVAL_SECONDS)}) from None
    return Response(status_code=204)


@app.delete("/v1/installations/{installation_id}", status_code=204)
async def forget(installation_id: str, request: Request) -> Response:
    """204 for an unknown ID too: the answer does not tell whether it existed."""
    request.app.state.store.forget(installation_id)
    return Response(status_code=204)


@app.get("/healthz")
async def healthz() -> dict[str, str]:
    return {"status": "ok"}
