import asyncio
import json
import os
from collections import defaultdict, deque
from contextlib import asynccontextmanager, suppress
from hashlib import sha256
from hmac import compare_digest
from pathlib import Path
from secrets import token_urlsafe
from time import monotonic, time

import httpx
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse
from pydantic import ValidationError

from .advisory import month_start
from .backtest import BacktestRequest, simulate
from .models import LiveQuote, Settings, Snapshot
from .notifications import config as notification_config
from .notifications import run as notify
from .risk import day_start
from .security import authenticated, signature
from .store import Store
from .worker import get_calendar, run


def enabled(name):
    return os.getenv(name, "").lower() == "true"


@asynccontextmanager
async def life(app):
    app.state.store = Store(os.getenv("GOLD_SQLITE_PATH") or "data/gold.sqlite3")
    app.state.allow_orders = enabled("GOLD_ENABLE_DEMO_EXECUTION")
    app.state.quote = None
    app.state.quote_version = 0
    app.state.quote_event = asyncio.Event()
    tasks = [asyncio.create_task(run(app.state.store, app.state.allow_orders))]
    telegram = notification_config()
    if telegram:
        tasks.append(asyncio.create_task(notify(app.state.store, *telegram)))
    try:
        yield
    finally:
        for task in tasks:
            task.cancel()
        for task in tasks:
            with suppress(asyncio.CancelledError):
                await task


app = FastAPI(title="Gold AI Trader", lifespan=life, docs_url=None, redoc_url=None, openapi_url=None)
request_window = defaultdict(deque)
BROWSER_SESSION = "gold_local_session"
BROWSER_LIFETIME = 30 * 86400


def local_browser(request):
    return (not os.getenv("GOLD_SUPABASE_URL") and enabled("GOLD_ENABLE_LOCAL_TEMP_AUTH") and
            request.client is not None and request.client.host in {"127.0.0.1", "::1"})


def session_digest(request):
    raw = request.cookies.get(BROWSER_SESSION, "")
    return sha256(raw.encode()).hexdigest() if len(raw) == 43 else ""


def check_local_origin(request):
    origin = request.headers.get("Origin")
    if (request.method not in {"GET", "HEAD", "OPTIONS"} and origin is not None and
            origin not in {"http://127.0.0.1:3030", "http://localhost:3030", "http://[::1]:3030"}):
        raise HTTPException(403, "Use the local dashboard to make changes")


@app.middleware("http")
async def boundary(request: Request, call_next):
    if request.url.path != "/health":
        now = monotonic()
        if len(request_window) >= 2000:
            for key in list(request_window):
                if not request_window[key] or request_window[key][-1] < now - 60:
                    del request_window[key]
        is_quote = request.url.path == "/bridge/v1/quote"
        key = ((request.client.host if request.client else "unknown"), is_quote)
        if key not in request_window and len(request_window) >= 2000:
            return JSONResponse({"detail": "Request limit reached"}, status_code=429)
        recent = request_window[key]
        while recent and recent[0] <= now - 60:
            recent.popleft()
        if len(recent) >= (900 if is_quote else 120):
            return JSONResponse({"detail": "Request limit reached"}, status_code=429)
        recent.append(now)
        raw_length = request.headers.get("Content-Length")
        if raw_length is not None and (not raw_length.isdecimal() or int(raw_length) > 2_000_000):
            return JSONResponse({"detail": "Request body exceeds limit"}, status_code=413)
    response = await call_next(request)
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


async def operator(request: Request):
    scheme, _, token = request.headers.get("Authorization", "").partition(" ")
    if local_browser(request) and not scheme and (digest := session_digest(request)):
        check_local_origin(request)
        if await asyncio.to_thread(request.app.state.store.browser_session_valid, digest, int(time())):
            return
    if scheme.lower() != "bearer" or not token or len(token) > 8192:
        raise HTTPException(401, "Sign in required")
    url = os.getenv("GOLD_SUPABASE_URL", "").rstrip("/")
    if url:
        key = os.getenv("GOLD_SUPABASE_PUBLISHABLE_KEY")
        owner = os.getenv("GOLD_OWNER_USER_ID")
        if not url.startswith("https://") or not key or not owner:
            raise HTTPException(503, "Authentication is not configured")
        try:
            async with httpx.AsyncClient(timeout=4) as client:
                response = await client.get(f"{url}/auth/v1/user", headers={
                    "apikey": key, "Authorization": f"Bearer {token}",
                })
            if response.status_code == 200 and response.json().get("id") == owner:
                return
        except (httpx.HTTPError, ValueError):
            raise HTTPException(503, "Authentication temporarily unavailable") from None
    else:
        expected = os.getenv("GOLD_OPERATOR_TOKEN", "")
        if len(expected) >= 32 and compare_digest(expected, token):
            return
        if local_browser(request):
            grant = await asyncio.to_thread(request.app.state.store.read, "local_temporary_login", {})
            if grant.get("expires", 0) > int(time()) and compare_digest(
                grant.get("sha256", ""), sha256(token.encode()).hexdigest()
            ):
                return
    raise HTTPException(401, "Sign in required")


@app.post("/api/session", dependencies=[Depends(operator)])
async def sign_in(request: Request, response: Response):
    if not local_browser(request):
        raise HTTPException(404, "Local browser sign-in is unavailable")
    check_local_origin(request)
    value = token_urlsafe(32)
    now = int(time())
    await asyncio.to_thread(request.app.state.store.add_browser_session, sha256(value.encode()).hexdigest(),
                            session_digest(request), now, now + BROWSER_LIFETIME)
    response.set_cookie(BROWSER_SESSION, value, max_age=BROWSER_LIFETIME, path="/engine",
                        httponly=True, samesite="strict")
    return {"signed_in": True}


@app.get("/api/session", dependencies=[Depends(operator)])
async def session():
    return {"signed_in": True}


@app.post("/api/session/logout")
async def sign_out(request: Request, response: Response):
    if not local_browser(request):
        raise HTTPException(404, "Local browser sign-out is unavailable")
    check_local_origin(request)
    digest = session_digest(request)
    if digest:
        await asyncio.to_thread(request.app.state.store.remove_browser_session, digest)
    response.delete_cookie(BROWSER_SESSION, path="/engine", httponly=True, samesite="strict")
    return {"signed_in": False}


@app.get("/health")
async def health():
    return {"service": "gold-ai-trader", "status": "ok", "mode": "demo"}


@app.post("/bridge/v1/poll")
async def bridge_poll(request: Request):
    key = os.getenv("GOLD_BRIDGE_KEY", "")
    length = 0
    chunks = []
    async for chunk in request.stream():
        length += len(chunk)
        if length > 160_000:
            raise HTTPException(413, "Snapshot too large")
        chunks.append(chunk)
    raw = b"".join(chunks)
    nonce = request.headers.get("X-Gold-Nonce", "")
    signed = request.headers.get("X-Gold-Signature", "")
    now = int(time())
    try:
        timestamp = int(request.headers.get("X-Gold-Time", "0"))
    except ValueError:
        raise HTTPException(401, "Invalid bridge request") from None
    if not authenticated(key, signed, timestamp, nonce, raw, now):
        raise HTTPException(401, "Invalid bridge request")
    try:
        snapshot = Snapshot.model_validate_json(raw)
    except ValidationError:
        raise HTTPException(422, "Invalid Exness demo snapshot") from None
    if abs(snapshot.t - now) > 45:
        raise HTTPException(409, "Expired snapshot")
    row, valid = await asyncio.to_thread(request.app.state.store.ingest, nonce, snapshot, now,
                                        request.app.state.allow_orders)
    if not valid:
        raise HTTPException(409, "Replay or stale snapshot")
    command = "WAIT"
    if row:
        payload = json.loads(row["payload"])
        fields = ["volume", "sl", "tp", "budget", "fixed_cost_per_lot", "min_free_margin",
                  "max_spread", "slippage_ticks", "ticket"]
        command = "|".join([row["id"], row["action"], str(row["expires"])] +
                           [str(payload.get(field, 0)) for field in fields])
    body = f"{now}\n{nonce}\n{command}".encode()
    answer = signature(key, "reply", now, nonce, body).encode() + b"\n" + body
    return Response(answer, media_type="text/plain", headers={"Cache-Control": "no-store"})


@app.post("/bridge/v1/quote", status_code=204)
async def bridge_quote(request: Request):
    if not local_browser(request):
        raise HTTPException(404, "Local quote stream is disabled")
    body = await request.body()
    if len(body) > 7000:
        raise HTTPException(413, "Quote too large")
    now = int(time())
    try:
        stamp = int(request.headers.get("X-Gold-Time", "0"))
        key = os.environ.get("GOLD_BRIDGE_KEY", "")
        if abs(stamp - now) > 5 or not authenticated(key, request.headers.get("X-Gold-Signature", ""), stamp,
                                                    request.headers.get("X-Gold-Nonce", ""), body, now, "quote"):
            raise HTTPException(401, "Invalid quote signature")
        quote = LiveQuote.model_validate_json(body)
    except (ValidationError, ValueError):
        raise HTTPException(422, "Invalid broker tick") from None
    state = request.app.state
    if not state.quote or quote.broker_ms >= state.quote["broker_ms"]:
        state.quote = {**quote.model_dump(mode="json"), "received_ms": int(time() * 1000)}
        state.quote_version += 1
        state.quote_event.set()
        state.quote_event = asyncio.Event()
    return Response(status_code=204)


api_auth = [Depends(operator)]


@app.get("/api/quote-stream", dependencies=api_auth)
async def quote_stream(request: Request):
    state = request.app.state
    async def updates():
        seen = -1
        while not await request.is_disconnected():
            wake = state.quote_event
            if seen != state.quote_version and state.quote:
                seen = state.quote_version
                if time() * 1000 - state.quote["received_ms"] <= 5000:
                    yield "data: " + json.dumps(state.quote, separators=(",", ":")) + "\n\n"
            try:
                await asyncio.wait_for(wake.wait(), 5)
            except TimeoutError:
                yield ": heartbeat\n\n"

    return StreamingResponse(updates(), media_type="text/event-stream", headers={"X-Accel-Buffering": "no"})


def recovery_active(store, now):
    path = Path(store.location).parent / "mt5-recovery.json"
    try:
        status = json.loads(path.read_text(encoding="utf-8"))
        return (status["state"] in {"watching", "starting", "maintenance"} and
                0 <= now - int(status["updated"]) <= 10)
    except (OSError, ValueError, TypeError, KeyError):
        return False


@app.get("/api/dashboard", dependencies=api_auth)
def dashboard(request: Request):
    store = request.app.state.store
    now = int(time())
    snapshot = store.read("snapshot")
    settings = store.settings()
    candle_rows = [] if not snapshot else snapshot["candles"].get(settings.timeframe, [])
    forming = snapshot.get("forming", {}).get(settings.timeframe) if snapshot else None
    last_sync = store.read("heartbeat", 0)
    fresh = bool(snapshot and snapshot["connected"] and now - last_sync <= 8 and now - snapshot["t"] <= 10)
    recovery = recovery_active(store, now)
    phase = "live" if fresh and now - snapshot["tick_time"] <= 15 else "quote_paused" if fresh else (
        "reconnecting" if recovery else "offline")
    account = None if not snapshot else {key: snapshot[key] for key in (
        "balance", "equity", "free_margin", "bid", "ask", "tick_time", "symbol", "positions", "pending",
    )}
    if account is not None:
        account["positions"] = [position_display(position, snapshot["contract"], settings)
                                for position in account["positions"]]
    deals = snapshot["deals"] if snapshot else []
    winners = [deal["net"] for deal in deals if deal["net"] > 0]
    losers = [deal["net"] for deal in deals if deal["net"] < 0]
    peak = store.read("equity_peak", 0)
    return {
        "connected": fresh,
        "feed": {"status": phase, "last_sync": last_sync or None, "recovery": recovery},
        "trade_ready": bool(snapshot and snapshot["trade_allowed"] and snapshot["connected"]
                            and now - snapshot["t"] <= 10 and now - snapshot["tick_time"] <= 15),
        "engine": store.read("mode"), "execution_enabled": request.app.state.allow_orders,
        "account": account, "candles": candle_rows, "forming_candle": forming, "settings": settings.model_dump(),
        "analysis": store.read("analysis"), "decision": store.read("decision"),
        "advisory": store.read("last_advisory"), "usage": store.usage(month_start(now)),
        "deals": deals, "commands": store.commands(), "events": store.audit(),
        "calendar": get_calendar(snapshot.get("calendar") if snapshot else None, now),
        "market_context": store.read("market_context"),
        "performance": {
            "realized": sum(deal["net"] for deal in deals),
            "realized_profit": sum(winners), "realized_loss": sum(losers),
            "today": sum(deal["net"] for deal in deals if deal["t"] >= day_start(now)),
            "count": len(deals), "wins": len(winners), "losses": len(losers),
            "average_win": sum(winners) / len(winners) if winners else None,
            "average_loss": sum(losers) / len(losers) if losers else None,
            "drawdown_pct": (peak - account["equity"]) * 100 / peak if account and peak else None,
            "profit_factor": sum(winners) / -sum(losers) if losers else None,
        },
    }


def position_display(position, contract, settings):
    floating = position["profit"] + position["swap"] + position["commission"]
    if not position["managed"]:
        return {**position, "net_floating": floating, "estimated_sl": None, "estimated_tp": None}
    direction = 1 if position["side"] == "BUY" else -1
    cost = settings.estimated_round_trip_commission_per_lot * position["lots"]
    fees = min(position["commission"], -cost)

    def at_level(price):
        if price <= 0:
            return None
        movement = direction * (price - position["open"]) / contract["tick"]
        tick_pnl = contract["tick_profit"] if movement >= 0 else contract["tick_loss"]
        return movement * tick_pnl * position["lots"] + position["swap"] + fees

    return {**position, "net_floating": floating, "estimated_sl": at_level(position["sl"]),
            "estimated_tp": at_level(position["tp"])}


@app.put("/api/settings", dependencies=api_auth)
def settings(value: Settings, request: Request):
    store = request.app.state.store
    if store.read("mode") == "running":
        raise HTTPException(409, "Stop the bot before changing settings")
    store.write("settings", value.model_dump())
    return value


@app.post("/api/control/{action}", dependencies=api_auth)
def control(action: str, request: Request):
    mode = {"start": "running", "stop": "stopped", "emergency-stop": "emergency"}.get(action)
    if not mode:
        raise HTTPException(404, "Unknown operation")
    if mode == "running" and not request.app.state.allow_orders:
        raise HTTPException(409, "Demo execution is disabled on this server")
    store = request.app.state.store
    now = int(time())
    if mode == "running":
        if store.read("mode") == "emergency":
            raise HTTPException(409, "Reset emergency stop before starting the demo bot")
        broker = store.read("snapshot")
        if not broker or not broker["connected"] or not broker["trade_allowed"] or now - broker["t"] > 30:
            raise HTTPException(409, "The MT5 demo execution bridge is unavailable")
    store.set_mode(mode, now)
    return {"mode": mode}


@app.post("/api/positions/{ticket}/close", dependencies=api_auth)
def close(ticket: str, request: Request):
    store = request.app.state.store
    snapshot = store.read("snapshot") or {}
    now = int(time())
    if (not request.app.state.allow_orders or not snapshot.get("connected") or not snapshot.get("trade_allowed") or
            now - snapshot.get("t", 0) > 10 or now - snapshot.get("tick_time", 0) > 15):
        raise HTTPException(409, "Demo execution is disabled or the feed is stale")
    if not any(position["ticket"] == ticket and position["managed"]
               for position in snapshot.get("positions", [])):
        raise HTTPException(404, "Managed demo position not found")
    command = store.queue("CLOSE", f"manual:{ticket}:{now // 30}", {"ticket": ticket}, now)
    if not command:
        raise HTTPException(409, "An order is already pending or unresolved")
    return {"command": command}


@app.post("/api/backtest", dependencies=api_auth)
def backtest(job: BacktestRequest, request: Request):
    now = int(time())
    store = request.app.state.store
    with store.transaction() as db:
        if now - store.value(db, "last_backtest_start", 0) < 60:
            raise HTTPException(429, "Backtests are limited to one run per minute")
        store.put(db, "last_backtest_start", now)
    result = simulate(job)
    store.write("last_backtest", result)
    return result
