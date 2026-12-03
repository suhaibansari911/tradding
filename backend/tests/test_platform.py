from datetime import UTC, datetime
from time import time

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from backend.app.backtest import mt5_history_job
from backend.app.main import app
from backend.app.models import (
    Acknowledgement,
    Candle,
    Deal,
    Position,
    Settings,
    Snapshot,
)
from backend.app.patterns import candle_patterns, neutral_candles
from backend.app.risk import market_guard, size_order
from backend.app.security import signature
from backend.app.store import Store
from backend.app.strategy import analyze, technical

NOW = int(datetime(2026, 12, 3, 14, 0, tzinfo=UTC).timestamp())
KEY = "a" * 64
TOKEN = "b" * 64


def candles(period=900, count=220, now=NOW):
    return [Candle(t=now - (count + 3 - i) * period,
                   o=2700 + i / 5, h=2701 + i / 5, l=2699 + i / 5, c=2700.4 + i / 5)
            for i in range(count)]


def snapshot(now=NOW, **overrides):
    return Snapshot.model_validate({
        "mode": "demo", "broker": "Exness", "currency": "USD", "symbol": "XAUUSD",
        "t": now, "tick_time": now - 2, "bid": 2700, "ask": 2700.2,
        "connected": True, "trade_allowed": True, "session_open": True,
        "balance": 100, "equity": 100, "free_margin": 100,
        "contract": {"tick": .01, "tick_profit": 1, "tick_loss": 1, "volume_min": .01,
                     "volume_max": 50, "volume_step": .01, "stop_distance": .02, "margin_per_lot": 200},
        "positions": [], "pending": 0, "deals": [], "candles": {"M15": [], "H1": []}, **overrides,
    })


def settings(**changes):
    return Settings(require_news=False, **changes)


def test_mt5_history_backtest_follows_the_configured_timeframe():
    broker = snapshot(candles={"M1": candles(60, 220), "M5": candles(300, 220),
                               "M15": candles(900, 220), "H1": candles(3600, 220)})
    frames = broker.model_dump(mode="json")
    archive = [bar.model_dump(mode="json") for bar in candles(60, 400)]

    job = mt5_history_job(frames, archive, settings(timeframe="M1"))
    assert job.timeframe == "M1"
    assert set(job.candles) == {"M1", "M5", "M15"}
    assert len(job.candles["M1"]) == 400
    assert job.start >= archive[199]["t"] + 60

    m5_archive = [bar.model_dump(mode="json") for bar in candles(300, 400)]
    default = mt5_history_job(frames, m5_archive, settings())
    assert default.timeframe == "M5" and set(default.candles) == {"M5", "M15", "H1"}
    assert len(default.candles["M5"]) == 400

    m15_archive = [bar.model_dump(mode="json") for bar in candles(900, 400)]
    higher = mt5_history_job(frames, m15_archive, settings(timeframe="M15"))
    assert higher.timeframe == "M15" and set(higher.candles) == {"M15", "H1", "H4"}

    assert mt5_history_job(frames, archive[:100], settings(timeframe="M1")) is None


def test_every_backtestable_timeframe_keeps_its_own_growing_archive(tmp_path):
    store = Store(tmp_path / "test.sqlite3")
    first = snapshot(candles={"M15": candles(900, 10)},
                     history_m15=candles(900, 40), history_m5=candles(300, 40), history_m1=candles(60, 40))
    assert store.ingest("archive-nonce-1", first, NOW, False)[1]
    assert [len(store.read(f"{tf}_archive", [])) for tf in ("m15", "m5", "m1")] == [40, 40, 40]

    later = snapshot(now=NOW + 1, candles={"M15": candles(900, 10)},
                     history_m5=candles(300, 40, now=NOW - 20 * 300))
    assert store.ingest("archive-nonce-2", later, NOW + 1, False)[1]
    assert len(store.read("m5_archive", [])) == 60
    assert store.read("snapshot").keys().isdisjoint({"history_m15", "history_m5", "history_m1"})


def test_indicator_calculations_and_warm_up():
    bars = candles()
    values = technical(bars)
    assert values["ema9"] > values["ema200"]
    assert values["rsi"] == pytest.approx(100)
    assert values["atr"] == pytest.approx(2)
    assert analyze({"M15": bars[:100]}, "M15").side == "WAIT"


def test_directional_candle_confirmation_and_volume_metrics():
    base = candles(count=21)
    falling = [Candle(t=bar.t, o=120 - i, h=121 - i, l=118 - i, c=119 - i, v=100)
               for i, bar in enumerate(base)]
    last = falling[-1].model_copy(update={"o": 99, "h": 102, "l": 98.9, "c": 101, "v": 120})
    prior = falling[-2].model_copy(update={"o": 100.5, "h": 101, "l": 98.9, "c": 99.5})
    source = [*falling[:-2], prior, last]
    assert "Bullish Engulfing" in candle_patterns(source, 1, .05)
    assert "Bearish Engulfing" not in candle_patterns(source, -1, .05)
    assert neutral_candles(last.model_copy(update={"c": last.o})) == ["Doji"]
    assert technical(source)["tick_volume_ratio"] == pytest.approx(1.2)


@pytest.mark.parametrize("side", ["BUY", "SELL"])
def test_contract_sizing_and_net_levels(side):
    sample = snapshot()
    config = settings()
    order = size_order(sample, config, side, 1, NOW)
    assert order.volume == .01
    price = sample.ask if side == "BUY" else sample.bid
    risk = (abs(price - order.sl) / .01 + config.slippage_ticks + 7) * order.volume
    gain = (abs(order.tp - price) / .01 - 7) * order.volume
    assert risk <= 5.000001
    assert gain >= 9.999
    assert gain >= 2 * risk - .001


def test_minimum_lot_and_margin_block():
    assert size_order(snapshot(free_margin=10.1), settings(), "BUY", 1, NOW) is None
    assert size_order(snapshot(), settings(risk_percent=.5), "BUY", 2, NOW) is None


@pytest.mark.parametrize(("target", "cap"), [(5, 2), (7, 3)])
def test_cash_presets_set_the_modeled_target_and_cap(target, cap):
    sample = snapshot()
    config = settings(profit_target=target, loss_cap=cap)
    order = size_order(sample, config, "BUY", .8, NOW)
    assert order is not None
    assert order.volume == .01
    assert (order.tp - sample.ask) / .01 * order.volume - .07 == pytest.approx(target)
    assert ((sample.ask - order.sl) / .01 + config.slippage_ticks + 7) * order.volume <= cap


def test_order_skips_setups_where_target_would_need_to_be_raised():
    config = settings(profit_target=3, loss_cap=2)
    assert size_order(snapshot(), config, "BUY", .85, NOW) is None


def test_fixed_lot_is_never_resized_and_variable_mode_is_explicit():
    base = snapshot()
    larger_minimum = base.model_copy(update={
        "contract": base.contract.model_copy(update={"volume_min": .02}),
    })
    assert size_order(larger_minimum, settings(), "BUY", 1, NOW) is None
    assert size_order(base, settings(fixed_lot=.015), "BUY", 1, NOW) is None
    assert size_order(base, settings(fixed_lot=.03), "BUY", 1, NOW) is None
    order = size_order(base, settings(fixed_lot=0), "BUY", 1, NOW)
    assert order.volume == .02


@pytest.mark.parametrize(("fields", "message"), [
    ({"connected": False}, "disconnected"),
    ({"tick_time": NOW - 31}, "expired"),
    ({"pending": 1}, "pending"),
    ({"session_open": False}, "closed"),
    ({"free_margin": 5}, "margin"),
    ({"ask": 2700.5}, "Spread"),
])
def test_risk_guards(fields, message):
    assert message in market_guard(snapshot(**fields), settings(), None, 100, NOW)


def test_daily_loss_and_news_unavailable():
    loss = Deal(ticket="1", t=NOW - 60, net=-10, side="SELL")
    assert "Daily loss" in market_guard(snapshot(deals=[loss]), settings(), None, 100, NOW)
    assert "calendar" in market_guard(snapshot(), Settings(), None, 100, NOW)


def test_queued_strategy_entry_rechecks_calendar_and_records_skip(tmp_path):
    store = Store(tmp_path / "platform.sqlite3")
    store.set_mode("running", NOW)
    rows = candles(count=2)
    signal = rows[-1].t
    state = snapshot(candles={"M15": rows})
    queued = store.queue("BUY", f"XAUUSD:M15:{signal}", {"signal_time": signal}, NOW)
    assert queued
    assert store.ingest("verify-calendar-before-entry", state, NOW, True) == (None, True)
    assert store.commands()[0]["state"] == "cancelled"
    history = store.read("entry_decisions")
    assert history[0]["outcome"] == "Skipped"
    assert "calendar" in history[0]["reason"]


def test_real_account_and_incomplete_candles_rejected():
    with pytest.raises(ValidationError):
        snapshot(mode="live")
    with pytest.raises(ValidationError):
        snapshot(candles={"M15": [Candle(t=NOW, o=1, h=2, l=1, c=2)]})


def test_persistent_commands_stop_and_replay(tmp_path):
    filename = tmp_path / "test.sqlite3"
    store = Store(filename)
    assert store.queue("BUY", "bar1", {}, NOW) is None
    store.set_mode("running", NOW)
    command = store.queue("BUY", "bar1", {}, NOW)
    assert command
    assert not store.queue("SELL", "bar2", {}, NOW)
    store = Store(filename)
    row, accepted = store.ingest("nonce-000001", snapshot(), NOW, allow_orders=True)
    assert accepted and row["id"] == command
    assert store.ingest("nonce-000001", snapshot(), NOW, allow_orders=True) == (None, False)
    assert store.ingest("nonce-000002", snapshot(), NOW, allow_orders=True) == (None, True)
    ack = Acknowledgement(id=command, status="FILLED", code=10009)
    assert store.ingest("nonce-000003", snapshot(ack=ack), NOW, allow_orders=True) == (None, True)
    assert store.commands()[0]["state"] == "filled"
    assert not store.queue("BUY", "bar1", {}, NOW)
    store.queue("BUY", "bar2", {}, NOW)
    store.set_mode("emergency", NOW)
    assert "cancelled" in {row["state"] for row in store.commands()}


def test_missing_ack_blocks_retry(tmp_path):
    store = Store(tmp_path / "test.sqlite3")
    store.set_mode("running", NOW)
    store.queue("BUY", "bar1", {}, NOW)
    assert store.ingest("nonce-000001", snapshot(), NOW, True)[0]
    assert store.ingest("nonce-000002", snapshot(NOW + 60), NOW + 60, True)[0] is None
    assert store.commands()[0]["state"] == "unknown"
    assert not store.queue("BUY", "bar2", {}, NOW + 60)


def test_ai_budget_is_durable(tmp_path):
    file = tmp_path / "test.sqlite3"
    store = Store(file)
    assert store.reserve_usage("call1", NOW, NOW - 86400, "model", 2.5, 5)
    assert not Store(file).reserve_usage("call2", NOW, NOW - 86400, "model", 2.51, 5)
    store.account_usage("call1", 200, 20, 1)
    assert store.usage(NOW - 86400)["input_tokens"] == 200
    assert store.reserve_usage("call2", NOW, NOW - 86400, "model", 3, 5)


def test_authenticated_http_and_signed_demo_heartbeat(monkeypatch, tmp_path):
    monkeypatch.setenv("GOLD_BRIDGE_KEY", KEY)
    monkeypatch.setenv("GOLD_OPERATOR_TOKEN", TOKEN)
    monkeypatch.setenv("GOLD_SQLITE_PATH", str(tmp_path / "test.sqlite3"))
    monkeypatch.setenv("GOLD_ENABLE_DEMO_EXECUTION", "false")
    now = int(time())
    body = snapshot(now).model_dump_json().encode()
    nonce = "integration-nonce"
    signed = signature(KEY, "poll", now, nonce, body)
    headers = {"X-Gold-Time": str(now), "X-Gold-Nonce": nonce, "X-Gold-Signature": signed}
    auth = {"Authorization": f"Bearer {TOKEN}"}
    with TestClient(app) as client:
        assert client.get("/api/dashboard").status_code == 401
        assert client.post("/api/control/start", headers=auth).status_code == 409
        assert client.post("/bridge/v1/poll", content=body).status_code == 401
        result = client.post("/bridge/v1/poll", content=body, headers=headers)
        assert result.status_code == 200
        mac, stamp, returned_nonce, command = result.text.split("\n")
        assert returned_nonce == nonce and command == "WAIT"
        signed_text = f"{stamp}\n{nonce}\nWAIT".encode()
        assert mac == signature(KEY, "reply", int(stamp), nonce, signed_text)
        assert client.post("/bridge/v1/poll", content=body, headers=headers).status_code == 409
        assert client.get("/api/dashboard", headers=auth).json()["connected"]


def test_emergency_latch_and_forming_candle_are_independent(monkeypatch, tmp_path):
    monkeypatch.setenv("GOLD_BRIDGE_KEY", KEY)
    monkeypatch.setenv("GOLD_OPERATOR_TOKEN", TOKEN)
    monkeypatch.setenv("GOLD_SQLITE_PATH", str(tmp_path / "test.sqlite3"))
    monkeypatch.setenv("GOLD_ENABLE_DEMO_EXECUTION", "true")
    auth = {"Authorization": f"Bearer {TOKEN}"}
    now = int(time())
    bar = Candle(t=now - 10, o=2700, h=2702, l=2699, c=2701)
    broker = snapshot(now, forming={"M5": bar})
    nonce = "local-relay-forming"
    body = broker.model_dump_json().encode()
    headers = {"X-Gold-Time": str(now), "X-Gold-Nonce": nonce,
               "X-Gold-Signature": signature(KEY, "poll", now, nonce, body)}
    with TestClient(app) as client:
        assert client.post("/api/control/start", headers=auth).status_code == 409
        assert client.post("/bridge/v1/poll", content=body, headers=headers).status_code == 200
        assert client.post("/api/control/emergency-stop", headers=auth).json()["mode"] == "emergency"
        assert client.post("/api/control/start", headers=auth).status_code == 409
        result = client.get("/api/dashboard", headers=auth).json()
        assert result["trade_ready"] and result["forming_candle"]["c"] == 2701
        assert not result["candles"]
        assert client.post("/api/control/stop", headers=auth).json()["mode"] == "stopped"
        assert client.post("/api/control/start", headers=auth).json()["mode"] == "running"
        assert client.post("/api/control/stop", headers=auth).json()["mode"] == "stopped"


def test_operator_test_order_delivered_once_while_automation_stays_stopped(tmp_path):
    store = Store(tmp_path / "test.sqlite3")
    command = store.queue("BUY", "dashboard-test:demo1234", {}, NOW, demo_test=True)
    assert command
    row, accepted = store.ingest("nonce-demo-test-1", snapshot(), NOW, True)
    assert accepted and row["id"] == command and store.read("mode") == "stopped"
    assert store.ingest("nonce-demo-test-2", snapshot(), NOW, True) == (None, True)
    store.set_mode("emergency", NOW)
    assert not store.queue("BUY", "dashboard-test:demo1235", {}, NOW, demo_test=True)


@pytest.mark.parametrize(("result", "operator_stop", "expected"), [
    ("FILLED", False, "running"),
    ("REJECTED", False, "stopped"),
    ("FILLED", True, "stopped"),
])
def test_optional_resume_requires_confirmed_demo_fill(tmp_path, result, operator_stop, expected):
    store = Store(tmp_path / "test.sqlite3")
    command = store.queue("BUY", "dashboard-test:resume1234", {"resume_after_fill": True},
                          NOW, demo_test=True)
    assert store.ingest("nonce-demo-test-1", snapshot(), NOW, True)[0]
    assert store.read("mode") == "stopped"
    if operator_stop:
        store.set_mode("stopped", NOW + 1)
    ack = Acknowledgement(id=command, status=result, code=10009 if result == "FILLED" else 10006)
    store.ingest("nonce-demo-test-2", snapshot(NOW + 2, ack=ack), NOW + 2, True)
    assert store.read("mode") == expected


def test_only_confirmed_test_position_can_have_a_companion(tmp_path):
    store = Store(tmp_path / "test.sqlite3")
    command = store.queue("BUY", "dashboard-test:hedge1234",
                          {"resume_after_fill": True, "allow_companion": True},
                          NOW, demo_test=True)
    assert store.ingest("nonce-demo-test-1", snapshot(hedging=True), NOW, True)[0]
    position = Position(ticket="41", managed=True, side="BUY", lots=.01, open=2700,
                        sl=2695, tp=2710, profit=0, swap=0, commission=0, command_id=command)
    ack = Acknowledgement(id=command, status="FILLED", code=10009)
    state = snapshot(NOW + 2, ack=ack, positions=[position], hedging=True)
    assert store.ingest("nonce-demo-test-2", state, NOW + 2, True)[0] is None
    assert store.test_companion(state) == ("41", 5)
    assert store.test_companion(state.model_copy(update={"hedging": False})) is None
    store.queue("SELL", "strategy:next", {"ticket": "41"}, NOW + 3)
    assert store.ingest("nonce-demo-test-3", state, NOW + 3, True)[0]["action"] == "SELL"
    two_positions = state.model_copy(update={"positions": [position, position.model_copy(update={"ticket": "42"})]})
    assert store.test_companion(two_positions) is None


def test_dashboard_lists_wins_losses_and_broker_levels(monkeypatch, tmp_path):
    monkeypatch.setenv("GOLD_OPERATOR_TOKEN", TOKEN)
    monkeypatch.setenv("GOLD_SQLITE_PATH", str(tmp_path / "test.sqlite3"))
    monkeypatch.delenv("GOLD_SUPABASE_URL", raising=False)
    now = int(time())
    position = Position(ticket="81", managed=True, side="BUY", lots=.01, open=2700, sl=2697,
                        tp=2710.07, profit=-.50, swap=0, commission=0, opened_at=now - 60)
    deals = [Deal(ticket="22", t=now - 120, side="BUY", net=12, price=2712,
                  entry_at=now - 600, entry_price=2700, position_id="41"),
             Deal(ticket="23", t=now - 80, side="SELL", net=-5, price=2705)]
    with TestClient(app) as client:
        app.state.store.ingest("position-chart-test", snapshot(now, positions=[position], deals=deals), now, False)
        auth = {"Authorization": f"Bearer {TOKEN}"}
        readout = client.get("/api/dashboard", headers=auth).json()
        assert readout["performance"]["realized_profit"] == 12
        assert readout["performance"]["realized_loss"] == -5
        assert readout["performance"]["realized"] == 7
        assert readout["deals"][0]["entry_price"] == 2700
        live = readout["account"]["positions"][0]
        assert live["opened_at"] == now - 60
        assert live["net_floating"] == -.50
        assert live["estimated_sl"] == pytest.approx(-3.07)
        assert live["estimated_tp"] == pytest.approx(10)


def test_local_session_and_close_controls(monkeypatch, tmp_path):
    monkeypatch.setenv("GOLD_OPERATOR_TOKEN", TOKEN)
    monkeypatch.setenv("GOLD_SQLITE_PATH", str(tmp_path / "test.sqlite3"))
    monkeypatch.setenv("GOLD_ENABLE_LOCAL_TEMP_AUTH", "true")
    monkeypatch.setenv("GOLD_ENABLE_DEMO_EXECUTION", "true")
    monkeypatch.delenv("GOLD_SUPABASE_URL", raising=False)
    now = int(time())
    position = Position(ticket="81", managed=True, side="BUY", lots=.01, open=2700, sl=2697,
                        tp=2710.07, profit=-.50, swap=0, commission=0)
    with TestClient(app, client=("127.0.0.1", 52222)) as client:
        response = client.post("/api/session", headers={"Authorization": f"Bearer {TOKEN}"})
        assert response.status_code == 200
        assert all(flag in response.headers["set-cookie"] for flag in ("HttpOnly", "SameSite=strict", "Path=/engine"))
        raw = response.cookies["gold_local_session"]
        headers = {"Cookie": f"gold_local_session={raw}"}
        app.state.store.ingest("close-control-fresh", snapshot(now, positions=[position]), now, True)
        assert client.get("/api/dashboard", headers=headers).status_code == 200
        assert client.post("/api/positions/81/close",
                           headers={**headers, "Origin": "https://external.example"}).status_code == 403
        assert not app.state.store.commands()
        assert client.post("/api/positions/81/close", headers=headers).status_code == 200
        assert [row["action"] for row in app.state.store.commands()] == ["CLOSE"]
        assert client.post("/api/session/logout", headers=headers).status_code == 200
        assert client.get("/api/dashboard", headers=headers).status_code == 401


def test_desktop_link_survives_local_window_and_revokes(monkeypatch, tmp_path):
    monkeypatch.setenv("GOLD_OPERATOR_TOKEN", TOKEN)
    monkeypatch.setenv("GOLD_SQLITE_PATH", str(tmp_path / "test.sqlite3"))
    monkeypatch.setenv("GOLD_ENABLE_LOCAL_TEMP_AUTH", "true")
    monkeypatch.delenv("GOLD_SUPABASE_URL", raising=False)
    origin = "https://tradding-ashy.vercel.app"
    with TestClient(app, client=("127.0.0.1", 52222)) as client:
        response = client.post("/api/session", headers={"Authorization": f"Bearer {TOKEN}"})
        assert response.status_code == 200
        stored = {"Cookie": f"gold_local_session={response.cookies['gold_local_session']}"}
        approved = client.post("/api/session/desktop-link", headers=stored).json()
        grant = {"Authorization": f"Desktop {approved['token']}", "Origin": origin}
        preflight = client.options("/api/dashboard", headers={"Origin": origin, "Access-Control-Request-Method": "GET"})
        assert preflight.status_code == 204
        assert preflight.headers["access-control-allow-origin"] == origin
        assert client.get("/api/dashboard", headers=grant).status_code == 200
        assert client.get("/api/dashboard", headers={**grant, "Origin": "https://example.com"}).status_code == 401
        assert client.post("/api/session", headers=grant).status_code == 401
        assert client.delete("/api/session/desktop-link", headers=grant).status_code == 200
        assert client.get("/api/dashboard", headers=grant).status_code == 401


def test_reconnect_keeps_last_chart_and_balances(monkeypatch, tmp_path):
    monkeypatch.setenv("GOLD_OPERATOR_TOKEN", TOKEN)
    monkeypatch.setenv("GOLD_SQLITE_PATH", str(tmp_path / "test.sqlite3"))
    monkeypatch.delenv("GOLD_SUPABASE_URL", raising=False)
    now = int(time())
    old = now - 30
    (tmp_path / "mt5-recovery.json").write_text(f'{{"state":"starting","updated":{now}}}', encoding="utf-8")
    prior_bar = Candle(t=old - 15, o=2700, h=2702, l=2699, c=2701)
    with TestClient(app) as client:
        app.state.store.ingest("cached-native-feed", snapshot(old, forming={"M5": prior_bar}), old, False)
        response = client.get("/api/dashboard", headers={"Authorization": f"Bearer {TOKEN}"}).json()
        assert response["feed"]["status"] == "reconnecting"
        assert response["feed"]["last_sync"] == old
        assert response["forming_candle"]["c"] == 2701
        assert response["account"]["balance"] == 100
        assert not response["trade_ready"]
