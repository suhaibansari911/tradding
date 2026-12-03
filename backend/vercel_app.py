"""Stateless Vercel API gateway for the continuously running Gold AI engine."""

import os
import re

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import StreamingResponse

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

OPERATOR_ROUTES = {
    "GET": {"dashboard", "quote-stream", "backtest/history"},
    "PUT": {"settings"},
    "POST": {"backtest", "backtest/history", "control/start", "control/stop", "control/emergency-stop"},
}


@app.api_route("/api/{path:path}", methods=["GET", "POST", "PUT"])
async def operator_gateway(path: str, request: Request):
    method = request.method
    if path not in OPERATOR_ROUTES[method] and not (
        method == "POST" and re.fullmatch(r"positions/[0-9]{1,20}/close", path)
    ):
        raise HTTPException(404, "Unknown engine route")

    auth = request.headers.get("Authorization", "")
    if not auth.lower().startswith("bearer ") or not auth[7:].strip() or len(auth) > 8199:
        raise HTTPException(401, "Sign in required")

    try:
        origin = httpx.URL(os.getenv("GOLD_ENGINE_ORIGIN", ""))
    except httpx.InvalidURL:
        raise HTTPException(503, "The persistent trading engine HTTPS origin is invalid") from None
    if (origin.scheme != "https" or not origin.host or origin.path != "/" or
            origin.query or origin.fragment or origin.userinfo):
        raise HTTPException(503, "The persistent trading engine HTTPS origin is not configured")

    headers = {"Authorization": auth}
    for key in ("content-type", "accept"):
        if key in request.headers:
            headers[key] = request.headers[key]
    content = None if method == "GET" else await request.body()
    if content is not None and len(content) > 2_000_000:
        raise HTTPException(413, "Request body exceeds limit")

    async def responses():
        try:
            async for chunk in upstream.aiter_bytes():
                yield chunk
        finally:
            await upstream.aclose()
            await client.aclose()

    client = httpx.AsyncClient(timeout=httpx.Timeout(30, connect=5), trust_env=False)
    try:
        url = origin.copy_with(path=f"/api/{path}", query=request.url.query.encode("ascii") or None)
        upstream = await client.send(client.build_request(method, url, headers=headers, content=content), stream=True)
    except httpx.HTTPError:
        await client.aclose()
        raise HTTPException(502, "The persistent trading engine is temporarily unavailable") from None

    forwarded = {key: upstream.headers[key] for key in ("content-type", "retry-after", "www-authenticate")
                 if key in upstream.headers}
    forwarded["cache-control"] = "no-store"
    return StreamingResponse(responses(), status_code=upstream.status_code, headers=forwarded)
