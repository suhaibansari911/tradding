import asyncio
import logging
import os
from dataclasses import asdict
from pathlib import Path
from time import time

from pydantic import ValidationError

from .advisory import advisory
from .market_context import make_context, overlap_guard
from .models import Calendar, Snapshot
from .risk import market_guard, net_position, size_order
from .strategy import STRATEGY_REVISION, Analysis, analyze

logger = logging.getLogger(__name__)


def get_calendar(native=None, now=None):
    now = int(time()) if now is None else now
    if native:
        calendar = Calendar.model_validate(native)
        if calendar.valid_until >= now:
            return calendar
    configured = os.getenv("GOLD_CALENDAR_FILE")
    if configured:
        try:
            calendar = Calendar.model_validate_json(Path(configured).read_bytes())
            return calendar if calendar.valid_until >= now else None
        except (ValidationError, OSError):
            return None
    return None


def update(store, allow_orders, now):
    raw = store.read("snapshot")
    if not raw:
        return
    snapshot = Snapshot.model_validate(raw)
    config = store.settings()
    mode = store.read("mode")
    context = store.read("market_context", {})
    if now - context.get("updated_at", 0) >= 10:
        context = make_context(store.read("m15_archive", []), now)
        store.write("market_context", context)
    if allow_orders and now - snapshot.tick_time <= 30 and now - snapshot.t <= 60 and snapshot.connected:
        for position in snapshot.positions:
            if not position.managed:
                continue
            limits = store.position_exit_limits(position.command_id)
            if limits is None:
                if position.sl > 0 and position.tp > 0:
                    continue  # Broker levels protect older positions without a recorded cash target.
                limits = config.profit_target, config.loss_cap
            profit_target, loss_cap = limits
            net = net_position(position, config)
            if net >= profit_target or net <= -loss_cap:
                store.queue("CLOSE", f"close:{position.ticket}:{now // 30}",
                            {"ticket": position.ticket}, now)
    bars = snapshot.candles.get(config.timeframe, [])
    if not bars:
        return
    if now - snapshot.t > 60 or now - snapshot.tick_time > 30:
        store.write("decision", "Waiting for a fresh broker tick")
        return
    bar_id = f"{config.timeframe}:{bars[-1].t}"
    preview = store.read("analysis_preview") or {}
    forming = snapshot.forming.get(config.timeframe)
    if forming and forming.t > bars[-1].t:
        if preview.get("candle_t") != forming.t or now - preview.get("evaluated_at", 0) >= 5:
            recent = {**snapshot.candles, config.timeframe: [*bars, forming]}
            visible = analyze(recent, config.timeframe)
            store.write("analysis_preview", {**asdict(visible), "candle_t": forming.t, "evaluated_at": now})
    elif preview:
        store.write("analysis_preview", None)
    closed = store.read("analysis") or {}
    closed_changed = closed.get("candle_t") != bars[-1].t or closed.get("timeframe") != config.timeframe or (
        closed.get("strategy_revision") != STRATEGY_REVISION or "blockers" not in closed or
        (closed.get("indicators") or {}).get("tick_volume") != bars[-1].v
    )
    if closed_changed:
        study = analyze(snapshot.candles, config.timeframe)
        closed = {**asdict(study), "candle_t": bars[-1].t, "evaluated_at": now,
                  "timeframe": config.timeframe, "strategy_revision": STRATEGY_REVISION}
        store.write("analysis", closed)
    if store.read("evaluated") == bar_id:
        if closed_changed and mode == "running" and closed["side"] == "WAIT":
            store.entry_decision(bar_id, now, "Skipped", "; ".join(closed["blockers"] or closed["reasons"]))
        return
    if not allow_orders or mode != "running":
        store.write("decision", "Demo automation is stopped")
        return
    study = Analysis(closed["side"], closed["score"], closed["reasons"], closed["indicators"],
                     closed["patterns"], closed["confirmations"], closed.get("blockers", []))
    store.write("evaluated", bar_id)
    if study.side == "WAIT":
        store.entry_decision(bar_id, now, "Skipped", "; ".join(study.blockers or study.reasons))
        return
    companion = store.test_companion(snapshot)
    guard = market_guard(snapshot, config, get_calendar(raw.get("calendar"), now), store.read("equity_peak", 0), now,
                         test_companion=companion is not None)
    if guard is None:
        guard = overlap_guard(context, config, bars[-1].t, now)
    if guard:
        store.entry_decision(bar_id, now, "Skipped", guard)
        return
    plan = size_order(snapshot, config, study.side, study.indicators["atr"], now,
                      reserved_risk=companion[1] if companion else 0.0)
    if plan is None:
        store.entry_decision(bar_id, now, "Skipped", "No broker lot fits the intended risk and margin limits")
        return
    if config.ai_required:
        _, error = advisory(store, snapshot, config, study, plan, now)
        if error:
            store.entry_decision(bar_id, now, "Skipped", error)
            return
    data = {**asdict(plan), "profit_target": config.profit_target, "loss_cap": config.loss_cap,
            "signal_time": bars[-1].t}
    if companion:
        data["ticket"] = companion[0]
    queued = store.queue(study.side, f"{snapshot.symbol}:{bar_id}", data, int(time()))
    if queued:
        store.entry_decision(bar_id, now, "Queued", f"{study.side} passed entry checks and is waiting for MT5")
    else:
        store.entry_decision(bar_id, now, "Skipped", "Duplicate or unresolved order blocked")


async def run(store, allow_orders):
    while True:
        try:
            await asyncio.to_thread(update, store, allow_orders, int(time()))
        except Exception:  # noqa: BLE001 — the execution loop must fail closed
            logger.error("Trading worker error. Automation suspended.")
            store.set_mode("stopped", int(time()))
        await asyncio.sleep(3)
