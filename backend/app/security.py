import hmac
import re
from hashlib import sha256

NONCE = re.compile(r"^[a-zA-Z0-9_.-]{12,80}$")


def signature(key: str, channel: str, timestamp: int, nonce: str, body: bytes) -> str:
    prefix = f"GOLD1\n{channel}\n{timestamp}\n{nonce}\n".encode()
    return hmac.new(key.encode(), prefix + body, sha256).hexdigest()


def authenticated(key, provided, timestamp, nonce, body, now, channel="poll"):
    if len(key) < 32 or not NONCE.fullmatch(nonce) or abs(now - timestamp) > 30:
        return False
    return hmac.compare_digest(signature(key, channel, timestamp, nonce, body), provided)
