"""Optional read-only Windows probe. The production transport is the MQL5 EA."""
import argparse
import json
import os
from secrets import token_hex
from time import sleep, time
from urllib.request import Request, urlopen

import MetaTrader5 as mt5

from .models import Snapshot
from .security import signature


def read_snapshot():
    account = mt5.account_info()
    terminal = mt5.terminal_info()
    if (not account or not terminal or not terminal.connected or
            account.trade_mode != mt5.ACCOUNT_TRADE_MODE_DEMO or account.currency != "USD" or
            "exness" not in f"{account.company} {account.server}".lower()):
        raise RuntimeError("Connect the terminal to an Exness USD demo account.")
    symbol = next((item for item in mt5.symbols_get(group="XAUUSD*") or []
                   if item.visible and item.name.upper() in {"XAUUSD", "XAUUSDM", "XAUUSDC", "XAUUSDR", "XAUUSDZ"}), None)
    if not symbol:
        raise RuntimeError("Make a supported XAUUSD symbol visible in MT5 Market Watch.")
    tick = mt5.symbol_info_tick(symbol.name)
    if not tick or not tick.bid or not tick.ask:
        raise RuntimeError("No broker quote received.")
    now = int(time())
    margin = mt5.order_calc_margin(mt5.ORDER_TYPE_BUY, symbol.name, symbol.volume_min, tick.ask)
    if margin is None or margin <= 0:
        raise RuntimeError("The broker did not return a margin estimate.")
    candles = {}
    for period in ("M1", "M5", "M15", "H1", "H4"):
        rows = mt5.copy_rates_from_pos(symbol.name, getattr(mt5, f"TIMEFRAME_{period}"), 1, 220)
        candles[period] = [] if rows is None else [
            {"t": int(row["time"]), "o": float(row["open"]), "h": float(row["high"]),
                 "l": float(row["low"]), "c": float(row["close"]), "v": int(row["tick_volume"])} for row in rows
        ]
    items = mt5.positions_get()
    orders = mt5.orders_get()
    if items is None or orders is None:
        raise RuntimeError("Broker order and position state is unavailable.")
    return Snapshot.model_validate({
        "mode": "demo", "broker": "Exness", "currency": account.currency, "symbol": symbol.name,
        "t": now, "tick_time": tick.time, "bid": tick.bid, "ask": tick.ask,
        "connected": True, "trade_allowed": False, "session_open": now - tick.time < 30,
        "balance": account.balance, "equity": account.equity, "free_margin": account.margin_free,
        "contract": {
            "tick": symbol.trade_tick_size, "tick_profit": symbol.trade_tick_value_profit,
            "tick_loss": symbol.trade_tick_value_loss, "volume_min": symbol.volume_min,
            "volume_max": symbol.volume_max, "volume_step": symbol.volume_step,
            "stop_distance": symbol.trade_stops_level * symbol.point, "margin_per_lot": margin / symbol.volume_min,
        },
        "positions": [{"ticket": str(item.ticket), "managed": False, "side": "BUY" if item.type == 0 else "SELL",
                           "lots": item.volume, "open": item.price_open, "sl": item.sl, "tp": item.tp, "profit": item.profit,
                           "swap": item.swap, "commission": 0} for item in items],
        "pending": len(orders), "deals": [], "candles": candles,
    })


def send_snapshot(snapshot, endpoint):
    if endpoint != "http://127.0.0.1:8870/bridge/v1/poll":
        raise RuntimeError("Use the documented loopback endpoint for the Windows probe.")
    key = os.environ.get("GOLD_BRIDGE_KEY", "")
    if len(key) < 32:
        raise RuntimeError("Set the bridge key in the local environment.")
    nonce = token_hex(20)
    timestamp = int(time())
    body = snapshot.model_dump_json().encode()
    request = Request(endpoint, data=body, headers={
        "Content-Type": "application/json", "X-Gold-Time": str(timestamp), "X-Gold-Nonce": nonce,
        "X-Gold-Signature": signature(key, "poll", timestamp, nonce, body),
    })
    with urlopen(request, timeout=8) as result:
        supplied, timestamp_reply, nonce_reply, command = result.read().decode().split("\n")
    response = f"{timestamp_reply}\n{nonce_reply}\n{command}".encode()
    expected = signature(key, "reply", int(timestamp_reply), nonce, response)
    if supplied != expected or nonce != nonce_reply or command != "WAIT":
        raise RuntimeError("Unexpected bridge response to the read-only probe.")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--terminal", required=True)
    parser.add_argument("--send-local", action="store_true")
    parser.add_argument("--watch", action="store_true", help="Refresh the read-only loopback snapshot")
    args = parser.parse_args()
    if not mt5.initialize(path=args.terminal, timeout=15000):
        raise SystemExit(f"MT5 local connection failed. Error {mt5.last_error()[0]}.")
    try:
        while True:
            try:
                snapshot = read_snapshot()
                if args.send_local or args.watch:
                    send_snapshot(snapshot, "http://127.0.0.1:8870/bridge/v1/poll")
                print(json.dumps({"mode": snapshot.mode, "symbol": snapshot.symbol,
                                  "ticks_age_seconds": int(time()) - snapshot.tick_time,
                                  "candles": {key: len(bars) for key, bars in snapshot.candles.items()},
                                  "bridge_ack_verified": args.send_local or args.watch}), flush=True)
            except (RuntimeError, OSError, ValueError) as error:
                if not args.watch:
                    raise
                print(f"Snapshot retry: {type(error).__name__}", flush=True)
            if not args.watch:
                break
            sleep(15)
    finally:
        mt5.shutdown()


if __name__ == "__main__":
    main()
