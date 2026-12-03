from dataclasses import dataclass, field
from statistics import median

import numpy as np
import pandas as pd

from .patterns import candle_patterns, chart_patterns, neutral_candles

STRATEGY_REVISION = 2
NEUTRAL_CHARTS = {"Pennant", "Symmetrical Triangle"}


@dataclass(frozen=True)
class Analysis:
    side: str
    score: int
    reasons: list[str]
    indicators: dict
    patterns: dict[str, list[str]] = field(default_factory=dict)
    confirmations: dict[str, bool] = field(default_factory=dict)
    blockers: list[str] = field(default_factory=list)


def technical(bars):
    frame = pd.DataFrame([bar.model_dump() for bar in bars], dtype=float)
    close = frame.c
    averages = {n: close.ewm(span=n, adjust=False).mean() for n in (9, 21, 50, 200)}
    move = close.diff().fillna(0)
    gain = move.clip(lower=0).ewm(alpha=1 / 14, adjust=False).mean()
    loss = -move.clip(upper=0).ewm(alpha=1 / 14, adjust=False).mean()
    rsi = np.divide(gain, (gain + loss).replace(0, np.nan)).fillna(0.5) * 100
    macd = close.ewm(span=12, adjust=False).mean() - close.ewm(span=26, adjust=False).mean()
    histogram = macd - macd.ewm(span=9, adjust=False).mean()
    low14, high14 = frame.l.rolling(14).min(), frame.h.rolling(14).max()
    stoch = (100 * (close - low14) / (high14 - low14).replace(0, np.nan)).fillna(50)
    tr = pd.concat((frame.h - frame.l, (frame.h - close.shift()).abs(),
                    (frame.l - close.shift()).abs()), axis=1).max(axis=1)
    atr = tr.ewm(alpha=1 / 14, adjust=False).mean()
    middle = close.rolling(20).mean()
    width = close.rolling(20).std(ddof=0) * 2
    prior = frame.iloc[-21:-1]
    older = frame.iloc[-41:-21]
    last = frame.iloc[-1]
    previous = frame.iloc[-2]
    data = {
        **{f"ema{n}": float(row.iloc[-1]) for n, row in averages.items()},
        "rsi": float(rsi.iloc[-1]), "macd": float(macd.iloc[-1]),
        "macd_histogram": float(histogram.iloc[-1]), "atr": float(atr.iloc[-1]),
        "stochastic_k": float(stoch.iloc[-1]), "stochastic_d": float(stoch.rolling(3).mean().iloc[-1]),
        "bb_upper": float((middle + width).iloc[-1]), "bb_lower": float((middle - width).iloc[-1]),
        "resistance": float(prior.h.max()), "support": float(prior.l.min()),
        "higher_high": bool(prior.h.max() > older.h.max()), "lower_low": bool(prior.l.min() < older.l.min()),
        "bullish_engulf": bool(previous.c < previous.o and last.c > last.o and
                               last.o <= previous.c and last.c >= previous.o),
        "bearish_engulf": bool(previous.c > previous.o and last.c < last.o and
                               last.o >= previous.c and last.c <= previous.o),
    }
    ema_gap = averages[50] - averages[200]
    data["golden_cross"] = bool(((ema_gap.shift(1) <= 0) & (ema_gap > 0)).tail(10).any())
    data["death_cross"] = bool(((ema_gap.shift(1) >= 0) & (ema_gap < 0)).tail(10).any())
    sample = [bar.v for bar in bars[-21:-1] if bar.v is not None and bar.v > 0]
    baseline = median(sample) if len(sample) == 20 else 0
    data["tick_volume"] = bars[-1].v
    data["tick_volume_ratio"] = bars[-1].v / baseline if baseline and bars[-1].v is not None else None
    data["volatility_ratio"] = float(atr.iloc[-1] / max(0.0001, atr.tail(20).mean()))
    return data


def indicator_checks(bars, values, bull, breakout):
    recent = bars[-31:-1]
    high, low = max(bar.h for bar in recent), min(bar.l for bar in recent)
    width = high - low
    retracement = high - bars[-1].l if bull else bars[-1].h - low
    ratio = retracement / width if width > 0 else 0
    values["fibonacci_retracement_ratio"] = round(ratio, 4)
    midpoint = (values["bb_upper"] + values["bb_lower"]) / 2
    k, d = values["stochastic_k"], values["stochastic_d"]
    return {
        "Moving averages": values["ema9"] > values["ema21"] > values["ema50"] if bull else
        values["ema9"] < values["ema21"] < values["ema50"],
        "Golden / death cross trend": values["ema50"] > values["ema200"] if bull else values["ema50"] < values["ema200"],
        "RSI": 50 < values["rsi"] < 75 if bull else 25 < values["rsi"] < 50,
        "MACD": values["macd_histogram"] > 0 if bull else values["macd_histogram"] < 0,
        "Bollinger Bands": midpoint <= bars[-1].c <= values["bb_upper"] + values["atr"] if bull else
        values["bb_lower"] - values["atr"] <= bars[-1].c <= midpoint,
        "MT5 tick volume": values["tick_volume_ratio"] is not None and values["tick_volume_ratio"] >= .8,
        "Fibonacci retracement": .236 <= ratio <= .786 or (breakout and 0 <= ratio < .236),
        "Stochastic": d < k < 90 if bull else 10 < k < d,
    }


def analyze(candles, timeframe):
    bars = candles.get(timeframe, [])
    larger = next((candles.get(tf, []) for tf in
                   {"M1": ["M5", "M15"], "M5": ["M15", "H1"], "M15": ["H1", "H4"], "H1": ["H4"], "H4": []}[timeframe]
                   if len(candles.get(tf, [])) >= 200), [])
    if len(bars) < 200 or (timeframe != "H4" and not larger):
        return Analysis("WAIT", 0, ["Waiting for 200 closed candles and higher-timeframe context"], {})
    values = technical(bars)
    atr = values["atr"]
    if atr <= 0:
        return Analysis("WAIT", 0, ["Cannot confirm patterns without a usable candle range"], values)
    bullish_chart = chart_patterns(bars, 1, atr)
    bearish_chart = chart_patterns(bars, -1, atr)
    patterns = {
        "bullish": candle_patterns(bars, 1, atr * .08) + [name for name in bullish_chart if name not in NEUTRAL_CHARTS],
        "bearish": candle_patterns(bars, -1, atr * .08) + [name for name in bearish_chart if name not in NEUTRAL_CHARTS],
        "neutral": neutral_candles(bars[-1]) + sorted((set(bullish_chart) | set(bearish_chart)) & NEUTRAL_CHARTS),
    }
    confirmation = technical(larger) if larger else values
    if timeframe == "H4":
        confirmation = {**values, "ema21": values["ema50"], "ema50": values["ema200"]}
    last = bars[-1]
    bull = values["ema9"] > values["ema21"] > values["ema50"] > values["ema200"]
    bear = values["ema9"] < values["ema21"] < values["ema50"] < values["ema200"]
    if not bull and not bear:
        return Analysis("WAIT", 0, ["EMA trend is mixed"], values, patterns)
    direction = "BUY" if bull else "SELL"
    confirmed = ((confirmation["ema21"] > confirmation["ema50"]) == bull and
                 confirmation["ema21"] != confirmation["ema50"])
    if not confirmed:
        return Analysis("WAIT", 25, ["EMA trend is ordered", "Higher timeframe is unconfirmed"], values, patterns)
    breakout = last.c > values["resistance"] if bull else last.c < values["support"]
    pullback = (last.l <= values["ema21"] < last.c if bull else last.h >= values["ema21"] > last.c)
    reasons = ["EMA 9/21/50/200 alignment", "Higher-timeframe trend agrees"]
    score = 45
    checks = [
        (breakout or pullback, 25, "Breakout" if breakout else "EMA pullback"),
        ((values["macd_histogram"] > 0 if bull else values["macd_histogram"] < 0), 12, "MACD agrees"),
        ((50 < values["rsi"] < 75 if bull else 25 < values["rsi"] < 50), 8, "RSI confirms"),
        ((values["higher_high"] if bull else values["lower_low"]), 5, "Market structure confirms"),
        ((values["bullish_engulf"] if bull else values["bearish_engulf"]), 5, "Engulfing candle"),
    ]
    for passed, points, text in checks:
        if passed:
            reasons.append(text)
            score += points
    checks = indicator_checks(bars, values, bull, breakout)
    supporting, opposing = ("bullish", "bearish") if bull else ("bearish", "bullish")
    blockers = []
    if score < 75:
        blockers.append(f"Closed-candle score {score}/100 is below the 75-point threshold")
    if not (breakout or pullback):
        blockers.append("No confirmed breakout or EMA pullback")
    if not patterns[supporting]:
        blockers.append(f"No confirmed {supporting} candle or chart pattern")
    if patterns[opposing]:
        blockers.append("An opposing pattern conflicts with the setup")
    if values["tick_volume_ratio"] is None:
        blockers.append("Waiting for 21 closed candles with MT5 tick volume")
    elif not checks["MT5 tick volume"]:
        blockers.append("Tick volume is below the confirmation threshold")
    if sum(checks.values()) < 6:
        blockers.append(f"{sum(checks.values())}/8 indicator checks confirm the setup; at least 6 are required")
    return Analysis(direction if not blockers else "WAIT", score, reasons, values, patterns, checks, blockers)
