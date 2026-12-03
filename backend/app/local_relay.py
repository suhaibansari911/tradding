"""Forward authenticated MT5 shared-folder messages to the loopback API."""

import os
from hmac import compare_digest
from pathlib import Path
from time import monotonic, sleep, time

import httpx

from .security import authenticated, signature


def forward(client, raw, key, seen):
    if len(raw) > 161_000:
        return None
    stamp, nonce, signed, body = raw.split(b"\n", 3)
    timestamp = int(stamp)
    nonce = nonce.decode("ascii")
    now = int(time())
    if nonce == seen or not authenticated(key, signed.decode("ascii"), timestamp, nonce, body, now):
        return None
    response = client.post("/bridge/v1/poll", content=body, headers={
        "Content-Type": "application/json", "X-Gold-Time": str(timestamp), "X-Gold-Nonce": nonce,
        "X-Gold-Signature": signed.decode("ascii"),
    })
    response.raise_for_status()
    mac, stamp, echoed, command = response.content.decode("ascii").split("\n")
    payload = f"{stamp}\n{echoed}\n{command}".encode()
    if echoed != nonce or abs(now - int(stamp)) > 30 or not compare_digest(
        mac, signature(key, "reply", int(stamp), nonce, payload)
    ):
        return None
    return nonce, response.content


def run():
    root = Path(os.environ["APPDATA"]) / "MetaQuotes" / "Terminal" / "Common" / "Files"
    key = os.environ["GOLD_BRIDGE_KEY"]
    seen = None
    quote_version = None
    outgoing = None
    next_error = 0.0
    with httpx.Client(base_url="http://127.0.0.1:8870", timeout=3, trust_env=False) as client:
        while True:
            try:
                if outgoing is None:
                    raw = (root / "GoldAI-local.request").read_bytes()
                    outgoing = forward(client, raw, key, seen)
                if outgoing:
                    nonce, response = outgoing
                    temporary = root / "GoldAI-local.relay.tmp"
                    temporary.write_bytes(response)
                    temporary.replace(root / "GoldAI-local.reply")
                    seen = nonce
                    outgoing = None
                quote_file = root / "GoldAI-local.quote"
                quote_stat = quote_file.stat()
                version = (quote_stat.st_mtime_ns, quote_stat.st_size)
                if version != quote_version:
                    stamp, nonce, signed, quote = quote_file.read_bytes().split(b"\n", 3)
                    now = int(time())
                    if authenticated(key, signed.decode("ascii"), int(stamp), nonce.decode("ascii"), quote, now, "quote"):
                        response = client.post("/bridge/v1/quote", content=quote, headers={
                            "Content-Type": "application/json", "X-Gold-Time": stamp.decode("ascii"),
                            "X-Gold-Nonce": nonce.decode("ascii"), "X-Gold-Signature": signed.decode("ascii"),
                        })
                        response.raise_for_status()
                    quote_version = version
            except FileNotFoundError:
                pass
            except (OSError, ValueError, httpx.HTTPError) as error:
                if monotonic() >= next_error:
                    print(f"Local MT5 relay retry: {type(error).__name__}", flush=True)
                    next_error = monotonic() + 2
            sleep(0.08)


if __name__ == "__main__":
    run()
