import asyncio
import logging
import os
import re

import httpx

logger = logging.getLogger(__name__)


def text_for(event):
    kind = event["code"]
    if kind == "operator_mode":
        return {"running": "Gold AI Trader demo bot started.", "stopped": "Gold AI Trader demo bot stopped.",
                "emergency": "Gold AI Trader emergency stop was enabled."}.get(event["detail"])
    if kind == "reconcile_required":
        return "Gold AI Trader is waiting for broker reconciliation. New commands are blocked."
    if kind == "broker_ack":
        state, _, _code = event["detail"].partition(" ")
        return {"FILLED": "Gold AI Trader received a confirmed demo execution.",
                "REJECTED": "Gold AI Trader received a demo order rejection.",
                "UNKNOWN": "Gold AI Trader received an uncertain demo execution response."}.get(state)
    return None


async def run(store, token, chat):
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    cursor = store.read("telegram_event", None)
    if cursor is None:
        cursor = max((event["id"] for event in store.audit()), default=0)
        store.write("telegram_event", cursor)
    async with httpx.AsyncClient(timeout=5) as client:
        while True:
            events = sorted((event for event in store.audit() if event["id"] > cursor), key=lambda event: event["id"])
            for event in events:
                message = text_for(event)
                if message:
                    # Mark before attempting delivery. A timeout cannot safely be retried without risk of duplicate delivery.
                    store.write("telegram_event", event["id"])
                    try:
                        result = await client.post(url, json={"chat_id": chat, "text": message})
                        if not result.is_success:
                            logger.warning("Telegram notification rejected. HTTP %s", result.status_code)
                    except httpx.HTTPError:
                        logger.warning("Telegram notification delivery could not be confirmed.")
                else:
                    store.write("telegram_event", event["id"])
                cursor = event["id"]
            await asyncio.sleep(15)


def config():
    token = os.getenv("GOLD_TELEGRAM_BOT_TOKEN", "")
    chat = os.getenv("GOLD_TELEGRAM_CHAT_ID", "")
    if (os.getenv("GOLD_ENABLE_TELEGRAM") == "true" and
            re.fullmatch(r"[0-9]+:[A-Za-z0-9_-]{24,100}", token) and re.fullmatch(r"-?[0-9]{1,25}", chat)):
        return token, chat
    return None
