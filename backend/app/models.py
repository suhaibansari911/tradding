from __future__ import annotations

import itertools
from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

Positive = Annotated[float, Field(gt=0, lt=1_000_000_000, allow_inf_nan=False)]
Money = Annotated[float, Field(ge=0, lt=1_000_000_000, allow_inf_nan=False)]
Timestamp = Annotated[int, Field(ge=1_600_000_000, le=4_102_444_800)]
Timeframe = Literal["M1", "M5", "M15", "H1", "H4"]
Side = Literal["BUY", "SELL"]
SYMBOLS = {"XAUUSD", "XAUUSDM", "XAUUSDC", "XAUUSDR", "XAUUSDZ"}
SECONDS = {"M1": 60, "M5": 300, "M15": 900, "H1": 3600, "H4": 14400}


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class Candle(StrictModel):
    t: Timestamp
    o: Positive
    h: Positive
    l: Positive
    c: Positive
    v: Annotated[int, Field(ge=0)] | None = None

    @model_validator(mode="after")
    def limits(self):
        if self.l > min(self.o, self.c) or self.h < max(self.o, self.c):
            raise ValueError("Invalid OHLC bounds")
        return self


class Contract(StrictModel):
    tick: Positive
    tick_profit: Positive
    tick_loss: Positive
    volume_min: Positive
    volume_max: Positive
    volume_step: Positive
    stop_distance: Money
    margin_per_lot: Positive

    @model_validator(mode="after")
    def limits(self):
        if self.volume_min > self.volume_max:
            raise ValueError("Invalid volume range")
        return self


class Position(StrictModel):
    ticket: Annotated[str, Field(pattern=r"^[0-9]{1,20}$")]
    managed: bool
    side: Side
    lots: Positive
    open: Positive
    sl: Money
    tp: Money
    profit: float
    swap: float
    commission: float
    command_id: Annotated[str, Field(pattern=r"^(?:[0-9a-f]{24})?$")] = ""
    opened_at: Timestamp | None = None


class Deal(StrictModel):
    ticket: Annotated[str, Field(pattern=r"^[0-9]{1,20}$")]
    t: Timestamp
    net: float
    side: Side
    price: Positive | None = None
    entry_at: Timestamp | None = None
    entry_price: Positive | None = None
    position_id: Annotated[str, Field(pattern=r"^[0-9]{1,20}$")] | None = None


class Acknowledgement(StrictModel):
    id: Annotated[str, Field(pattern=r"^[0-9a-f]{24}$")]
    status: Literal["FILLED", "REJECTED", "UNKNOWN"]
    code: Annotated[int, Field(ge=0, le=100_000)]


class Snapshot(StrictModel):
    mode: Literal["demo"]
    broker: Literal["Exness"]
    currency: Literal["USD"]
    symbol: Annotated[str, Field(min_length=6, max_length=8)]
    t: Timestamp
    tick_time: Timestamp
    bid: Positive
    ask: Positive
    connected: bool
    trade_allowed: bool
    session_open: bool
    hedging: bool = False
    balance: Money
    equity: Money
    free_margin: float
    contract: Contract
    positions: Annotated[list[Position], Field(max_length=100)]
    pending: Annotated[int, Field(ge=0, le=100)]
    deals: Annotated[list[Deal], Field(max_length=250)]
    candles: Annotated[dict[Timeframe, list[Candle]], Field(min_length=1, max_length=5)]
    forming: Annotated[dict[Timeframe, Candle | None], Field(max_length=5)] = Field(default_factory=dict)
    ack: Acknowledgement | None = None
    calendar: Calendar | None = None
    history_m15: Annotated[list[Candle], Field(max_length=950)] = Field(default_factory=list)
    history_m5: Annotated[list[Candle], Field(max_length=950)] = Field(default_factory=list)
    history_m1: Annotated[list[Candle], Field(max_length=950)] = Field(default_factory=list)

    @model_validator(mode="after")
    def limits(self):
        if self.symbol.upper() not in SYMBOLS or self.ask < self.bid or self.tick_time > self.t + 5:
            raise ValueError("Invalid Exness gold quote")
        for timeframe, bars in self.candles.items():
            period = SECONDS[timeframe]
            if len(bars) > 260 or any(bar.t + period > self.t + 2 for bar in bars):
                raise ValueError("Candle must be closed")
            if any(a.t >= b.t for a, b in itertools.pairwise(bars)):
                raise ValueError("Candles must be ordered and unique")
        for timeframe, bar in self.forming.items():
            closed = self.candles.get(timeframe)
            if bar and (bar.t > self.t + 2 or (closed and bar.t <= closed[-1].t)):
                raise ValueError("Invalid forming candle")
        for period, history in ((900, self.history_m15), (300, self.history_m5), (60, self.history_m1)):
            if any(bar.t + period > self.t + 2 for bar in history) or any(
                a.t >= b.t for a, b in itertools.pairwise(history)
            ):
                raise ValueError("Historical archive must contain sorted closed bars")
        return self


class LiveQuote(StrictModel):
    symbol: Annotated[str, Field(min_length=6, max_length=8)]
    broker_ms: Annotated[int, Field(ge=1_600_000_000_000, le=4_102_444_800_000)]
    bid: Positive
    ask: Positive
    digits: Annotated[int, Field(ge=0, le=8)]
    point: Positive
    forming: Annotated[dict[Timeframe, Candle | None], Field(max_length=5)]

    @model_validator(mode="after")
    def limits(self):
        if self.symbol.upper() not in SYMBOLS or self.ask < self.bid:
            raise ValueError("Invalid gold tick")
        return self


class Settings(StrictModel):
    timeframe: Timeframe = "M5"
    initial_capital: Positive = 100
    profit_target: Positive = 10
    loss_cap: Positive = 5
    fixed_lot: Annotated[float, Field(ge=0, le=100, allow_inf_nan=False)] = 0.01
    risk_percent: Annotated[float, Field(gt=0, le=5)] = 5
    daily_loss: Positive = 10
    weekly_loss: Positive = 25
    max_consecutive_losses: Annotated[int, Field(ge=1, le=20)] = 2
    max_daily_trades: Annotated[int, Field(ge=1, le=20)] = 5
    loss_cooldown_minutes: Annotated[int, Field(ge=0, le=1440)] = 15
    max_drawdown_pct: Annotated[float, Field(gt=0, le=40)] = 15
    max_spread: Positive = 0.35
    max_atr: Positive = 35
    min_free_margin: Money = 10
    estimated_round_trip_commission_per_lot: Money = 7
    estimated_swap_cost_per_lot: Money = 0
    slippage_ticks: Annotated[int, Field(ge=0, le=1000)] = 10
    require_news: bool = True
    require_overlap: bool = False
    overlap_min_samples: Annotated[int, Field(ge=12, le=200)] = 20
    overlap_volatility_cap: Annotated[float, Field(gt=1, le=5)] = 1.75
    blackout_before_min: Annotated[int, Field(ge=0, le=180)] = 30
    blackout_after_min: Annotated[int, Field(ge=0, le=180)] = 30
    session_start_utc: Annotated[int, Field(ge=0, le=23)] = 7
    session_end_utc: Annotated[int, Field(ge=1, le=24)] = 21
    ai_required: bool = False
    ai_min_interval_seconds: Annotated[int, Field(ge=60, le=86_400)] = 900
    ai_min_confidence: Annotated[float, Field(ge=0, le=1)] = 0.65

    @model_validator(mode="after")
    def limits(self):
        if self.session_start_utc >= self.session_end_utc:
            raise ValueError("Session start must precede end in UTC")
        return self


class Event(StrictModel):
    t: Timestamp
    title: Annotated[str, Field(min_length=1, max_length=200)]
    source: Annotated[str, Field(min_length=1, max_length=200)]
    currency: Annotated[str, Field(pattern=r"^[A-Z]{3}$")] = "USD"
    importance: Literal["high", "medium"] = "high"
    timed: bool = True
    actual: float | None = None
    forecast: float | None = None
    previous: float | None = None


class Calendar(StrictModel):
    valid_until: Timestamp
    events: Annotated[list[Event], Field(max_length=400)]
    source: str = "Configured calendar"
    observed_at: Timestamp | None = None
    coverage_until: Timestamp | None = None


class Advisory(StrictModel):
    decision: Literal["BUY", "SELL", "WAIT"]
    confidence: Annotated[float, Field(ge=0, le=1)]
    trend: Literal["BULLISH", "BEARISH", "NEUTRAL"]
    reasoning: str
    entry: float | None
    stop_loss: float | None
    take_profit: float | None
    risk_assessment: str
    expires_at: datetime
    invalidation: list[str]
