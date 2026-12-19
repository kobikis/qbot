"""The Owner's one-time recovery code: 100 random bits, shown once, kept only as a hash."""

import hashlib
import hmac
import secrets

# Crockford's base32: no I, L, O or U, so the code reads back without mix-ups.
_ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
_READ_AS = str.maketrans({"O": "0", "I": "1", "L": "1"})


def new_code() -> str:
    """Like 7K2QF-0RM9D-XW4TB-HC81N."""
    symbols = "".join(secrets.choice(_ALPHABET) for _ in range(20))
    return "-".join(symbols[i : i + 5] for i in range(0, 20, 5))


def _normalise(code: str) -> str:
    return "".join(ch for ch in code.upper().translate(_READ_AS) if ch.isalnum())


def code_hash(code: str) -> str:
    return hashlib.sha256(_normalise(code).encode()).hexdigest()


def matches(code: str, stored_hash: str) -> bool:
    """Whether `code` is the stored one, however it was typed (case, spaces, dashes)."""
    return hmac.compare_digest(code_hash(code), stored_hash)
