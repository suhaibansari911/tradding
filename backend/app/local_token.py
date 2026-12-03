"""Issue a temporary code for a localhost dashboard instance."""

import os
from hashlib import sha256
from secrets import token_urlsafe
from time import time

from .store import Store

if __name__ == "__main__":
    store = Store(os.getenv("GOLD_SQLITE_PATH") or "data/gold.sqlite3")
    token = "gold-" + token_urlsafe(18)
    store.write("local_temporary_login", {"sha256": sha256(token.encode()).hexdigest(),
                                           "expires": int(time()) + 1800})
    print(token)
