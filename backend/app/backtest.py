import itertools
from typing import Annotated

from pydantic import Field, model_validator

from .models import (
    SECONDS,
    Candle,
    Positive,
    Settings,
    StrictModel,
    Timeframe,
    Timestamp,
)
from .strategy import analyze

HIGHER = {"M1": ("M5", "M15"), "M5": ("M15", "H1"), "M15": ("H1", "H4"), "H1": ("H4",), "H4": ()}


class BacktestRequest(StrictModel):
    candles: Annotated[dict[Timeframe, list[Candle]], Field(min_length=1, max_length=5)]
    start: Timestamp
    end: Timestamp
    initial: Positive = 100
    spread: Annotated[float, Field(ge=0, le=20)] = 0.35
    commission: Annotated[float, Field(ge=0, le=20)] = 0.15
    slippage: Annotated[float, Field(ge=0, le=20)] = 0.10
    risk_pct: Annotated[float, Field(gt=0, le=5)] = 1
    timeframe: Timeframe = "M15"

    @model_validator(mode="after")
    def ordered(self):
        if self.start >= self.end:
            raise ValueError("Start must precede end")
        for rows in self.candles.values():
            if len(rows) > 10000 or any(a.t >= b.t for a, b in itertools.pairwise(rows)):
                raise ValueError("Use at most 10000 time-ordered, unique bars per timeframe")
        if len(self.candles.get(self.timeframe, [])) < 250:
            raise ValueError("At least 250 bars are required for the test timeframe")
        if HIGHER[self.timeframe] and not any(len(self.candles.get(tf, [])) >= 200 for tf in HIGHER[self.timeframe]):
            raise ValueError("Supply at least 200 higher-timeframe bars")
        return self


def mt5_history_job(snapshot, archive, settings):
    """Build a simulation from the archived closed candles of the configured timeframe."""
    if not snapshot:
        return None
    timeframe = settings.timeframe
    frames = snapshot["candles"]
    data = {tf: frames.get(tf, []) for tf in HIGHER[timeframe]}
    data[timeframe] = archive
    confirmations = [rows[199]["t"] + SECONDS[tf] for tf, rows in data.items()
                     if tf != timeframe and len(rows) >= 200]
    if len(archive) < 250 or not confirmations:
        return None
    start = max(archive[199]["t"] + SECONDS[timeframe], min(confirmations))
    if sum(bar["t"] >= start for bar in archive) < 10:
        return None
    return BacktestRequest(candles=data, start=start, end=archive[-1]["t"], timeframe=timeframe,
                           initial=settings.initial_capital, risk_pct=settings.risk_percent)


def simulate(job):
    from bisect import bisect_right

    config = Settings()
    bars = job.candles[job.timeframe]
    frames = {tf: [bar.t + SECONDS[tf] for bar in rows] for tf, rows in job.candles.items()}
    eligible = [(index, bar) for index, bar in enumerate(bars) if index >= 200 and job.start <= bar.t <= job.end]
    split = max(1, int(len(eligible) * 0.6))
    account = peak = job.initial
    max_drawdown = 0.0
    position = None
    trades, curve = [], []
    wins, losses = 0.0, 0.0
    cost = job.spread + job.commission + job.slippage
    for index, bar in eligible[split:]:
        if position is None:
            known = {}
            for tf, rows in job.candles.items():
                boundary = bisect_right(frames[tf], bar.t)
                known[tf] = rows[max(0, boundary - 220):boundary]
            view = analyze(known, job.timeframe)
            if view.side == "WAIT":
                continue
            distance = 2 * view.indicators["atr"]
            if distance <= 0:
                continue
            direction = 1 if view.side == "BUY" else -1
            budget = min(account * job.risk_pct / 100, config.loss_cap)
            ounces = budget / (distance + cost)
            position = direction, bar.o, distance, ounces, bar.t
        direction, entry, distance, ounces, opened = position
        stop, target = entry - direction * distance, entry + direction * 2 * distance
        slipped_stop = min(bar.o, stop) if direction > 0 else max(bar.o, stop)
        hit_stop = bar.l <= stop if direction > 0 else bar.h >= stop
        hit_target = bar.h >= target if direction > 0 else bar.l <= target
        if not hit_stop and not hit_target:
            continue
        filled = slipped_stop if hit_stop else target
        net = (direction * (filled - entry) - cost) * ounces
        account = max(0, account + net)
        peak = max(peak, account)
        max_drawdown = max(max_drawdown, 100 * (peak - account) / peak)
        wins += max(net, 0)
        losses += min(net, 0)
        trades.append({"opened": opened, "closed": bar.t, "side": "BUY" if direction > 0 else "SELL",
                       "entry": entry, "exit": filled, "net": round(net, 4)})
        curve.append({"t": bar.t, "equity": round(account, 4)})
        position = None
        if account <= 0:
            break
    count = len(trades)
    return {"ending_equity": account, "net": account - job.initial, "count": count,
            "wins": sum(trade["net"] > 0 for trade in trades), "max_drawdown": max_drawdown,
            "profit_factor": wins / -losses if losses else None, "trades": trades, "equity": curve,
            "open_excluded": position is not None,
            "start": eligible[split][1].t if len(eligible) > split else None,
            "method": "Final 40% chronologically. Continuous position sizes. Stop first if levels share a candle."}
