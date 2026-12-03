"""Rule-based price patterns on the latest closed candles."""

from dataclasses import dataclass
from itertools import pairwise
from statistics import mean


@dataclass(frozen=True)
class Shape:
    o: float
    h: float
    l: float
    c: float

    @property
    def span(self):
        return self.h - self.l

    @property
    def body(self):
        return abs(self.c - self.o)

    @property
    def upper(self):
        return self.h - max(self.o, self.c)

    @property
    def lower(self):
        return min(self.o, self.c) - self.l


def oriented(bars, direction):
    return [Shape(bar.o, bar.h, bar.l, bar.c) if direction == 1 else Shape(-bar.o, -bar.l, -bar.h, -bar.c)
            for bar in bars]


def candle_patterns(bars, direction, tolerance):
    rows = oriented(bars[-9:], direction)
    first, prior, last = rows[-3:]
    down = rows[-4].c < rows[0].c - tolerance
    rises = last.c > last.o
    confirm = rises and last.c > prior.h
    wick = prior.span > tolerance and prior.body <= prior.span * .35
    shadow = max(prior.body * 2, prior.span * .55)
    lower_reversal = wick and prior.lower >= shadow and prior.upper <= .15 * prior.span
    upper_reversal = wick and prior.upper >= shadow and prior.lower <= .15 * prior.span
    last_three = rows[-3:]
    soldiers = all(row.c > row.o and row.body >= .55 * row.span and row.span > tolerance for row in last_three)
    names = (
        ("Hammer", "Shooting Star"), ("Inverted Hammer", "Hanging Man"),
        ("Bullish Engulfing", "Bearish Engulfing"), ("Piercing Line", "Dark Cloud Cover"),
        ("Morning Star", "Evening Star"), ("Three White Soldiers", "Three Black Crows"),
        ("Bullish Harami", "Bearish Harami"), ("Dragonfly Doji", "Gravestone Doji"),
        ("Tweezer Bottom", "Tweezer Top"), ("Bullish Marubozu", "Bearish Marubozu"),
    )
    checks = (
        down and confirm and lower_reversal and prior.body > prior.span * .1,
        down and confirm and upper_reversal,
        down and rises and prior.o > prior.c and last.o <= prior.c and last.c >= prior.o,
        down and rises and prior.o > prior.c and last.o <= prior.c + tolerance and
        (prior.o + prior.c) / 2 < last.c < prior.o,
        down and first.o > first.c and first.body >= .55 * first.span and prior.body <= first.body * .35 and
        prior.c < first.c + tolerance and rises and last.c > (first.o + first.c) / 2,
        soldiers and all(a.o <= b.o <= a.c and b.c > a.c for a, b in pairwise(last_three)),
        down and rises and prior.o > prior.c and last.body <= prior.body * .5 and prior.c < last.o < last.c < prior.o,
        down and confirm and lower_reversal and prior.body <= prior.span * .1,
        down and rises and prior.o > prior.c and abs(last.l - prior.l) <= tolerance and last.c > (prior.o + prior.c) / 2,
        rises and last.span > tolerance and last.body >= .9 * last.span,
    )
    return [pair[direction == -1] for pair, passed in zip(names, checks, strict=True) if passed]


def neutral_candles(bar):
    shape = Shape(bar.o, bar.h, bar.l, bar.c)
    if shape.span <= 0 or shape.body <= .1 * shape.span:
        return ["Doji"]
    if shape.body <= .35 * shape.span and min(shape.upper, shape.lower) >= .22 * shape.span:
        return ["Spinning Top"]
    return []


def pivots(rows, high):
    source = [row.h if high else row.l for row in rows]
    sign = 1 if high else -1
    return [(i, value) for i, value in enumerate(source[2:-2], start=2)
            if all(sign * value > sign * other for other in (*source[i - 2:i], *source[i + 1:i + 3]))]


def chart_patterns(bars, direction, atr):
    rows = oriented(bars[-60:], direction)
    base, last = rows[:-1], rows[-1]
    high_points, low_points = pivots(base, True), pivots(base, False)
    tolerance = .55 * atr
    price = last.c
    prior = base[-1].c
    found = []
    pairs = {
        "head": ("Inverse Head & Shoulders", "Head & Shoulders"),
        "double": ("Double Bottom", "Double Top"),
        "triple": ("Triple Bottom", "Triple Top"),
        "flag": ("Bull Flag", "Bear Flag"),
        "triangle": ("Ascending Triangle", "Descending Triangle"),
        "wedge": ("Falling Wedge", "Rising Wedge"),
    }

    def breakout(level):
        return prior <= level < price and last.c > last.o

    def add(kind):
        found.append(pairs[kind][direction == -1])

    if len(low_points) >= 2:
        left, right = low_points[-2:]
        neckline = max(row.h for row in base[left[0]:right[0] + 1])
        if (right[0] - left[0] >= 5 and neckline - max(left[1], right[1]) >= atr and
                abs(left[1] - right[1]) <= tolerance and breakout(neckline)):
            add("double")
    if len(low_points) >= 3:
        left, middle, right = low_points[-3:]
        neckline = max(row.h for row in base[left[0]:right[0] + 1])
        if middle[0] - left[0] >= 4 and right[0] - middle[0] >= 4 and breakout(neckline):
            if max(left[1], middle[1], right[1]) - min(left[1], middle[1], right[1]) <= tolerance:
                add("triple")
            if abs(left[1] - right[1]) <= tolerance and middle[1] < min(left[1], right[1]) - tolerance:
                add("head")

    consolidation = base[-12:]
    pivot_high = max(row.h for row in consolidation)
    impulse = base[-13].c - base[-25].c
    width = pivot_high - min(row.l for row in consolidation)
    if (impulse > 3 * atr and width < .75 * impulse and breakout(pivot_high) and
            mean(row.c for row in consolidation[:6]) > mean(row.c for row in consolidation[6:])):
        add("flag")

    if len(high_points) >= 2 and len(low_points) >= 2:
        h0, h1 = high_points[-2:]
        l0, l1 = low_points[-2:]
        upper = (h1[1] - h0[1]) / (h1[0] - h0[0])
        lower = (l1[1] - l0[1]) / (l1[0] - l0[0])
        end = len(base)
        cap = h1[1] + upper * (end - h1[0])
        floor = l1[1] + lower * (end - l1[0])
        recent = end - max(h1[0], l1[0]) <= 12
        if recent and cap > floor and breakout(cap):
            if abs(h1[1] - h0[1]) <= tolerance and l1[1] > l0[1] + tolerance:
                add("triangle")
            if upper < lower < 0 and h1[1] < h0[1] - tolerance:
                add("wedge")
            if upper < 0 < lower:
                found.append("Symmetrical Triangle")
                if impulse > 3 * atr:
                    found.append("Pennant")

    if direction == 1:
        base_left, base_mid, base_right = (base[-36:-24], base[-24:-12], base[-12:])
        levels = [mean(row.c for row in section) for section in (base_left, base_mid, base_right)]
        ceiling = max(row.h for row in base_left)
        bowl = levels[1] + atr < min(levels[0], levels[2])
        if bowl and abs(levels[2] - levels[0]) <= 2 * atr and breakout(ceiling):
            found.append("Rounding Bottom")
            rim = max(row.h for row in base[-12:-5])
            handle = min(row.l for row in base[-5:])
            depth = ceiling - min(row.l for row in base_mid)
            if abs(rim - ceiling) <= atr and .15 * depth <= rim - handle <= .5 * depth:
                found.append("Cup & Handle")
    return found
