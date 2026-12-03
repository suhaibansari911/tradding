"""Queue one explicitly requested, safeguarded local demo validation order."""

import argparse
import os
import re
from dataclasses import asdict
from time import time

from .models import Snapshot
from .risk import demo_test_buy
from .store import Store


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--request-id", required=True)
    parser.add_argument("--submit-demo-buy", action="store_true", required=True)
    parser.add_argument("--resume-after-fill", action="store_true")
    parser.add_argument("--allow-companion", action="store_true")
    args = parser.parse_args()
    if not re.fullmatch(r"[a-z0-9-]{12,48}", args.request_id):
        raise SystemExit("A stable lowercase test request ID is required.")
    store = Store(os.getenv("GOLD_SQLITE_PATH") or "data/gold.sqlite3")
    prior = next((row for row in store.commands() if row["dedupe"] == f"dashboard-test:{args.request_id}"), None)
    if prior:
        raise SystemExit(f"Request already recorded as {prior['id']} ({prior['state']}). No duplicate queued.")
    raw = store.read("snapshot")
    if not raw:
        raise SystemExit("No broker snapshot is available.")
    snapshot = Snapshot.model_validate(raw)
    if args.allow_companion and not snapshot.hedging:
        raise SystemExit("The broker has not confirmed that the demo account supports separate hedged positions.")
    now = int(time())
    config = store.settings()
    order = demo_test_buy(snapshot, config, now)
    if not order:
        raise SystemExit("Demo test blocked by quote freshness, exposure, session, margin, spread or risk.")
    data = {**asdict(order), "profit_target": config.profit_target, "loss_cap": config.loss_cap,
            "resume_after_fill": args.resume_after_fill, "allow_companion": args.allow_companion}
    order_id = store.queue("BUY", f"dashboard-test:{args.request_id}", data, now, demo_test=True)
    if not order_id:
        raise SystemExit("Demo test blocked: stop the bot and resolve any outstanding command.")
    print(f"Queued one demo test BUY, command {order_id}.")


if __name__ == "__main__":
    main()
