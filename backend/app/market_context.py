from datetime import UTC, datetime
from functools import lru_cache
from itertools import combinations
from statistics import median
from zoneinfo import ZoneInfo

from .models import SECONDS

SESSIONS = (
    ("Sydney", ZoneInfo("Australia/Sydney"), 8, 17),
    ("Tokyo", ZoneInfo("Asia/Tokyo"), 9, 18),
    ("London", ZoneInfo("Europe/London"), 8, 17),
    ("New York", ZoneInfo("America/New_York"), 8, 17),
)
PAIRS = tuple(combinations((name for name, *_ in SESSIONS), 2))


@lru_cache(maxsize=6000)
def sessions_at(stamp):
    utc = datetime.fromtimestamp(stamp, UTC)
    sessions = []
    for name, zone, start, end in SESSIONS:
        local = utc.astimezone(zone)
        if local.weekday() < 5 and start <= local.hour < end:
            sessions.append(name)
    return tuple(sessions)


def _ranges(rows):
    return [bar["h"] - bar["l"] for bar in rows if bar["h"] > bar["l"]]


def _profile(names, rows):
    ranges = _ranges(rows)
    return {
        "name": " + ".join(names), "samples": len(rows),
        "days": len({bar["t"] // 86400 for bar in rows}),
        "median_range": round(median(ranges), 3) if ranges else None,
        "up_pct": round(100 * sum(bar["c"] > bar["o"] for bar in rows) / len(rows), 1) if rows else None,
    }


def make_context(archive, now):
    active = sessions_at(now - now % 60)
    period = SECONDS["M15"]
    bars = [row for row in archive if row["t"] + period <= now]
    interval = now - now % period
    while active and interval > now - 32400 and sessions_at(interval - period) == active:
        interval -= period
    before = [(row, sessions_at(row["t"])) for row in bars if row["t"] < interval] if active else [
        (row, sessions_at(row["t"])) for row in bars
    ]
    sessions = [_profile((name,), [row for row, group in before if name in group]) for name, *_ in SESSIONS]
    overlaps = [_profile(pair, [row for row, group in before if all(name in group for name in pair)]) for pair in PAIRS]
    history = _profile(active, [row for row, group in before if group == active]) if len(active) >= 2 else None
    current = [row for row in bars if row["t"] >= interval and sessions_at(row["t"]) == active] if active else []
    ranges = _ranges(current[-8:])
    typical = history["median_range"] if history else None
    ratio = median(ranges) / typical if ranges and typical else None
    return {
        "updated_at": now, "active": active, "sessions": sessions, "overlaps": overlaps,
        "last_bar": bars[-1]["t"] if bars else None, "archive_bars": len(bars),
        "archive_start": bars[0]["t"] if bars else None,
        "comparable": history, "current_samples": len(current),
        "volatility_ratio": round(ratio, 3) if ratio is not None else None,
    }


def overlap_guard(context, configuration, signal_time, now):
    if not configuration.require_overlap:
        return None
    active = sessions_at(now - now % 60)
    if len(active) < 2:
        return "Waiting for overlapping market sessions"
    if sessions_at(signal_time) != active:
        return "Signal candle is outside the current overlap"
    prior = context["comparable"]
    if (not prior or prior["samples"] < configuration.overlap_min_samples or prior["days"] < 3
            or context["last_bar"] is None or now - context["last_bar"] > 1900):
        return "Waiting for comparable confirmed MT5 overlap history"
    if context["current_samples"] < 2 or context["volatility_ratio"] is None:
        return "Waiting for two closed M15 bars in this overlap"
    if context["volatility_ratio"] > configuration.overlap_volatility_cap:
        return "Current overlap is more volatile than the historical limit"
    return None
