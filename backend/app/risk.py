from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal


@dataclass(frozen=True)
class Order:
    side: str
    volume: float
    sl: float
    tp: float
    budget: float
    fixed_cost_per_lot: float
    min_free_margin: float
    max_spread: float
    slippage_ticks: int


def day_start(now):
    return now - now % 86_400


def week_start(now):
    day = datetime.fromtimestamp(now, UTC).weekday()
    return day_start(now) - day * 86_400


def net_position(position, config):
    remaining_cost = config.estimated_round_trip_commission_per_lot * position.lots
    charged = min(0.0, position.commission)
    return position.profit + position.swap + min(charged, -remaining_cost)


def market_guard(snapshot, config, calendar, peak, now, *, test_companion=False):
    if not snapshot.connected or not snapshot.trade_allowed:
        return "Broker disconnected or trade permission disabled"
    if now - snapshot.tick_time > 30 or now - snapshot.t > 60 or snapshot.tick_time > now + 5:
        return "Quote expired"
    if not snapshot.session_open:
        return "Broker session is closed"
    if snapshot.pending or (snapshot.positions and not test_companion):
        return "An existing position or pending order is active"
    hour = datetime.fromtimestamp(now, UTC).hour
    if not config.session_start_utc <= hour < config.session_end_utc:
        return "Outside the configured UTC session"
    if snapshot.ask - snapshot.bid > config.max_spread:
        return "Spread exceeds the limit"
    if snapshot.free_margin <= config.min_free_margin:
        return "Minimum free margin not met"
    if peak > 0 and 100 * (peak - snapshot.equity) / peak >= config.max_drawdown_pct:
        return "Maximum account drawdown reached"
    today = [deal for deal in snapshot.deals if deal.t >= day_start(now)]
    if len(today) >= config.max_daily_trades:
        return "Daily trade count reached"
    if sum(deal.net for deal in today) <= -config.daily_loss:
        return "Daily loss budget reached"
    if sum(deal.net for deal in snapshot.deals if deal.t >= week_start(now)) <= -config.weekly_loss:
        return "Weekly loss budget reached"
    recent = sorted(snapshot.deals, key=lambda deal: deal.t, reverse=True)
    streak = next((i for i, deal in enumerate(recent) if deal.net >= 0), len(recent))
    if streak >= config.max_consecutive_losses:
        return "Consecutive loss limit reached"
    if recent and recent[0].net < 0 and now - recent[0].t < config.loss_cooldown_minutes * 60:
        return "Loss cooldown active"
    if config.require_news:
        if (calendar is None or calendar.valid_until < now or
                (calendar.coverage_until is not None and calendar.coverage_until < now + config.blackout_before_min * 60)):
            return "Verified economic calendar coverage is unavailable"
        for event in calendar.events:
            if event.timed and event.t - config.blackout_before_min * 60 <= now <= event.t + config.blackout_after_min * 60:
                return f"Economic news blackout: {event.currency} {event.title}"
            if not event.timed and event.importance == "high" and day_start(event.t) == day_start(now):
                return f"High-impact release time is unconfirmed: {event.currency} {event.title}"
    return None


def round_tick(price, tick, up):
    mode = ROUND_CEILING if up else ROUND_FLOOR
    step = Decimal(str(tick))
    return float((Decimal(str(price)) / step).to_integral_value(rounding=mode) * step)


def size_order(snapshot, config, side, atr, now, *, reserved_risk=0.0):
    if not 0 < atr <= config.max_atr:
        return None
    contract = snapshot.contract
    buy = side == "BUY"
    entry = snapshot.ask if buy else snapshot.bid
    spread = snapshot.ask - snapshot.bid
    distance = max(2 * atr, contract.stop_distance + spread + contract.tick)
    sl = round_tick(entry - distance if buy else entry + distance, contract.tick, up=not buy)
    cost = config.estimated_round_trip_commission_per_lot + config.estimated_swap_cost_per_lot
    stop_ticks = abs(entry - sl) / contract.tick + config.slippage_ticks
    risk_per_lot = stop_ticks * contract.tick_loss + cost
    today = sum(deal.net for deal in snapshot.deals if deal.t >= day_start(now))
    week = sum(deal.net for deal in snapshot.deals if deal.t >= week_start(now))
    budget = min(snapshot.equity * config.risk_percent / 100, config.loss_cap,
                 config.daily_loss + min(today, 0) - reserved_risk,
                 config.weekly_loss + min(week, 0) - reserved_risk)
    lot_cap = min(contract.volume_max, budget / risk_per_lot, config.profit_target / (2 * risk_per_lot),
                  (snapshot.free_margin - config.min_free_margin) / contract.margin_per_lot)
    if lot_cap < contract.volume_min:
        return None
    base, step = Decimal(str(contract.volume_min)), Decimal(str(contract.volume_step))
    if config.fixed_lot > 0:
        volume = config.fixed_lot
        if volume < contract.volume_min or volume > lot_cap + 1e-9:
            return None
        increments = (Decimal(str(volume)) - base) / step
        if increments != increments.to_integral_value():
            return None
    else:
        increments = ((Decimal(str(lot_cap)) - base) / step).to_integral_value(rounding=ROUND_FLOOR)
        volume = float(base + increments * step)
    if volume * risk_per_lot > budget + 1e-8 or sl <= 0:
        return None
    gain_ticks = (config.profit_target / volume + cost) / contract.tick_profit
    tp_distance = gain_ticks * contract.tick
    if tp_distance < contract.stop_distance + contract.tick:
        return None
    tp = round_tick(entry + tp_distance if buy else entry - tp_distance, contract.tick, up=buy)
    if tp <= 0:
        return None
    return Order(side, volume, sl, tp, budget, cost, config.min_free_margin,
                 config.max_spread, config.slippage_ticks)


def demo_test_buy(snapshot, config, now):
    """Build the operator-requested 0.01-lot verification order from a fresh demo quote."""
    if (snapshot.mode != "demo" or not snapshot.connected or not snapshot.trade_allowed or
            not snapshot.session_open or snapshot.positions or snapshot.pending or
            not -5 <= now - snapshot.tick_time <= 10 or not -5 <= now - snapshot.t <= 10):
        return None
    contract = snapshot.contract
    spread = snapshot.ask - snapshot.bid
    volume = 0.01
    lot_steps = (Decimal("0.01") - Decimal(str(contract.volume_min))) / Decimal(str(contract.volume_step))
    if (spread > config.max_spread or not contract.volume_min <= volume <= contract.volume_max or
            lot_steps != lot_steps.to_integral_value() or
            snapshot.free_margin - volume * contract.margin_per_lot < config.min_free_margin):
        return None
    today = [deal for deal in snapshot.deals if deal.t >= day_start(now)]
    weekly = [deal for deal in snapshot.deals if deal.t >= week_start(now)]
    if len(today) >= config.max_daily_trades:
        return None
    budget = min(5, config.loss_cap, snapshot.equity * config.risk_percent / 100,
                 config.daily_loss + min(0, sum(deal.net for deal in today)),
                 config.weekly_loss + min(0, sum(deal.net for deal in weekly)))
    cost = config.estimated_round_trip_commission_per_lot + config.estimated_swap_cost_per_lot
    if budget <= cost * volume:
        return None
    # Reserve some room for the quote to move before the EA rechecks the cash cap.
    reference = snapshot.ask + max(spread, 0.15) + config.slippage_ticks * contract.tick
    stop_distance = (budget - cost * volume) / (volume * contract.tick_loss) * contract.tick
    sl = round_tick(reference - stop_distance, contract.tick, up=True)
    take_distance = (config.profit_target + cost * volume) / (volume * contract.tick_profit) * contract.tick
    tp = round_tick(snapshot.ask + take_distance, contract.tick, up=True)
    if sl <= 0 or sl >= snapshot.bid - contract.stop_distance or tp <= snapshot.ask + contract.stop_distance:
        return None
    return Order("BUY", volume, sl, tp, budget, cost, config.min_free_margin,
                 config.max_spread, config.slippage_ticks)
