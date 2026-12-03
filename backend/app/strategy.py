from dataclasses import dataclass

import numpy as np
import pandas as pd


@dataclass(frozen=True)
class Analysis:
    side: str
    score: int
    reasons: list[str]
    indicators: dict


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
        "bb_upper": float((middle + width).iloc[-1]), "bb_lower": float((middle - width).iloc[-1]),
        "resistance": float(prior.h.max()), "support": float(prior.l.min()),
        "higher_high": bool(prior.h.max() > older.h.max()), "lower_low": bool(prior.l.min() < older.l.min()),
        "bullish_engulf": bool(previous.c < previous.o and last.c > last.o and
                               last.o <= previous.c and last.c >= previous.o),
        "bearish_engulf": bool(previous.c > previous.o and last.c < last.o and
                               last.o >= previous.c and last.c <= previous.o),
    }
    data["volatility_ratio"] = float(atr.iloc[-1] / max(0.0001, atr.tail(20).mean()))
    return data


def analyze(candles, timeframe):
    bars = candles.get(timeframe, [])
    larger = next((candles.get(tf, []) for tf in
                   {"M5": ["M15", "H1"], "M15": ["H1", "H4"], "H1": ["H4"], "H4": []}[timeframe]
                   if len(candles.get(tf, [])) >= 200), [])
    if len(bars) < 200 or (timeframe != "H4" and not larger):
        return Analysis("WAIT", 0, ["Waiting for 200 closed candles and higher-timeframe context"], {})
    values = technical(bars)
    confirmation = technical(larger) if larger else values
    if timeframe == "H4":
        confirmation = {**values, "ema21": values["ema50"], "ema50": values["ema200"]}
    last = bars[-1]
    bull = values["ema9"] > values["ema21"] > values["ema50"] > values["ema200"]
    bear = values["ema9"] < values["ema21"] < values["ema50"] < values["ema200"]
    if not bull and not bear:
        return Analysis("WAIT", 0, ["EMA trend is mixed"], values)
    direction = "BUY" if bull else "SELL"
    confirmed = ((confirmation["ema21"] > confirmation["ema50"]) == bull and
                 confirmation["ema21"] != confirmation["ema50"])
    if not confirmed:
        return Analysis("WAIT", 25, ["EMA trend is ordered", "Higher timeframe is unconfirmed"], values)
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
    return Analysis(direction if score >= 75 and (breakout or pullback) else "WAIT", score, reasons, values)
