import json
import os
from datetime import UTC, datetime
from secrets import token_hex

from openai import OpenAI, OpenAIError
from pydantic import ValidationError

from .models import Advisory


def month_start(now):
    return int(datetime.fromtimestamp(now, UTC).replace(day=1, hour=0, minute=0, second=0).timestamp())


def settings_from_env():
    model = os.getenv("GOLD_OPENAI_MODEL") or "gpt-6.1-terra"
    key = os.getenv("OPENAI_API_KEY")
    rates = (os.getenv("GOLD_OPENAI_INPUT_USD_PER_MILLION"), os.getenv("GOLD_OPENAI_OUTPUT_USD_PER_MILLION"))
    if not key or not all(rates):
        return None
    values = tuple(float(rate) for rate in rates)
    if not all(0 < value < 1_000 for value in values):
        return None
    return key, model, *values


def advisory(store, snapshot, configuration, analysis, plan, now):
    credentials = settings_from_env()
    if not credentials:
        return None, "OpenAI API key and verified token rates are missing"
    last = store.read("last_ai_at", 0)
    if now - last < configuration.ai_min_interval_seconds:
        return None, "AI minimum interval active"
    key, model, input_rate, output_rate = credentials
    cap = float(os.getenv("GOLD_OPENAI_MONTHLY_USD") or 5)
    bars = snapshot.candles[configuration.timeframe][-12:]
    context = json.dumps({
        "bid": snapshot.bid, "ask": snapshot.ask, "spread": snapshot.ask - snapshot.bid,
        "time_utc_unix": now, "indicators": analysis.indicators, "setup": analysis.side,
        "score": analysis.score, "reasons": analysis.reasons, "candles": [bar.model_dump() for bar in bars],
        "risk": {"daily_limit": configuration.daily_loss, "intended_order_cap": plan.budget,
                 "drawdown_limit": configuration.max_drawdown_pct},
        "planned_stop": plan.sl, "planned_target": plan.tp,
    }, separators=(",", ":"))
    rules = ("Advisory for a demo gold system. Evaluate only the supplied closed-candle setup. "
             "Respond WAIT if it is inconsistent. Use an ISO UTC expiry within 120 seconds of the provided "
             "time. Do not infer news. Prices are suggestions and cannot override deterministic risk controls.")
    max_output = 320
    # Byte length plus a schema allowance conservatively reserves this bounded prompt.
    reserve_input = len(context.encode()) + len(rules.encode()) + 2400
    reservation = (reserve_input * input_rate + max_output * output_rate) / 1_000_000
    call_id = token_hex(12)
    if not store.reserve_usage(call_id, now, month_start(now), model, reservation, cap):
        return None, "Monthly AI budget reached"
    store.write("last_ai_at", now)
    try:
        client = OpenAI(api_key=key, timeout=7, max_retries=0)
        response = client.responses.parse(model=model, instructions=rules, input=context,
                                          text_format=Advisory, max_output_tokens=max_output, store=False)
    except (OpenAIError, ValidationError, ValueError):
        return None, "AI timed out or returned invalid output"
    if response.usage:
        incoming, outgoing = response.usage.input_tokens, response.usage.output_tokens
        cost = (incoming * input_rate + outgoing * output_rate) / 1_000_000
        store.account_usage(call_id, incoming, outgoing, cost)
    advice = response.output_parsed
    if advice is None or advice.expires_at.utcoffset() is None or not now < advice.expires_at.timestamp() <= now + 120:
        return None, "AI decision expired or was missing"
    store.write("last_advisory", advice.model_dump(mode="json"))
    if advice.decision != analysis.side or advice.confidence < configuration.ai_min_confidence:
        return None, "AI did not confirm the deterministic setup"
    return advice, None
