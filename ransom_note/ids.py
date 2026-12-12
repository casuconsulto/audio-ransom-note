"""ulids, implemented locally (no dependency).

why ulid over uuid (spec §4.2): sortable by creation time, so `order by id`
is chronological in sqlite without a second index, and ids stay short enough
to read aloud in an audition ui. 48-bit ms timestamp + 80 bits randomness,
crockford base32.
"""
import os
import time

_ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"


def new_ulid(now_ms: int | None = None) -> str:
    """return a fresh 26-char ulid."""
    ts = int(time.time() * 1000) if now_ms is None else now_ms
    rand = int.from_bytes(os.urandom(10), "big")
    value = (ts << 80) | rand
    chars = []
    for _ in range(26):
        chars.append(_ALPHABET[value & 31])
        value >>= 5
    return "".join(reversed(chars))
