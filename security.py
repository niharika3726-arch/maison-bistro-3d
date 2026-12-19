"""Security utilities: password hashing, revocable signed sessions, QR/session HMAC, and rate limiting."""

import base64
import hashlib
import hmac
import json
import os
import secrets
import time
import uuid
from collections import defaultdict, deque
from typing import Deque, Dict, Optional

SESSION_COOKIE_NAME = "maison_staff_session"
SESSION_TTL_SECONDS = 60 * 60 * 12  # 12 hours

_RAW_SECRET = os.getenv("MAISON_SECRET_KEY") or os.getenv("MAISON_HMAC_SECRET")
_ENV = os.getenv("MAISON_ENV", "development").lower()

if _ENV == "production" and (not _RAW_SECRET or len(_RAW_SECRET.strip()) < 16):
    raise RuntimeError(
        "MAISON_SECRET_KEY (at least 16 characters) is required when MAISON_ENV=production."
    )

SECRET_KEY: str = _RAW_SECRET.strip() if _RAW_SECRET else secrets.token_urlsafe(32)


def normalize_phone(phone: str) -> str:
    """Normalize phone strings to digits-only for reliable duplicate & cancellation checks.

    For 10-digit Indian numbers vs +91XXXXXXXXXX, strip leading zeros and keep
    consistent canonical digits (last 10 digits if 12-digit 91-prefixed or 11-digit 0-prefixed).
    """
    digits = "".join(ch for ch in (phone or "") if ch.isdigit())
    if len(digits) == 12 and digits.startswith("91"):
        return digits[2:]
    if len(digits) == 11 and digits.startswith("0"):
        return digits[1:]
    return digits


def hash_password(password: str, salt: Optional[str] = None) -> str:
    salt_hex = salt or secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        salt_hex.encode("utf-8"),
        200_000,
    )
    return f"pbkdf2_sha256${salt_hex}${dk.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    try:
        algo, salt_hex, _ = stored_hash.split("$", 2)
        if algo != "pbkdf2_sha256":
            return False
        candidate = hash_password(password, salt=salt_hex)
        return hmac.compare_digest(candidate, stored_hash)
    except Exception:
        return False


def sign_table(session_id: str) -> str:
    """Sign a dining session or table identifier with HMAC-SHA256."""
    return hmac.new(
        SECRET_KEY.encode("utf-8"),
        f"table:{session_id}".encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()[:24]


def verify_table_signature(session_id: str, sig: Optional[str]) -> bool:
    if not sig or not session_id:
        return False
    expected = sign_table(session_id)
    # Support 24-char current sigs and 16-char legacy sigs cleanly
    if len(sig) == 16:
        return hmac.compare_digest(expected[:16], sig)
    return hmac.compare_digest(expected, sig)


def create_session_token(username: str, role: str) -> tuple[str, str, int]:
    """Return (signed_token, jti, exp_epoch) for revocable server-side sessions."""
    jti = uuid.uuid4().hex
    exp = int(time.time()) + SESSION_TTL_SECONDS
    payload = {
        "u": username,
        "r": role,
        "jti": jti,
        "exp": exp,
    }
    raw = base64.urlsafe_b64encode(
        json.dumps(payload, separators=(",", ":")).encode("utf-8")
    ).decode("ascii")
    sig = hmac.new(
        SECRET_KEY.encode("utf-8"), raw.encode("ascii"), hashlib.sha256
    ).hexdigest()
    return f"{raw}.{sig}", jti, exp


def verify_session_token(token: Optional[str]) -> Optional[Dict[str, object]]:
    if not token or "." not in token:
        return None
    try:
        raw, sig = token.rsplit(".", 1)
        expected = hmac.new(
            SECRET_KEY.encode("utf-8"), raw.encode("ascii"), hashlib.sha256
        ).hexdigest()
        if not hmac.compare_digest(sig, expected):
            return None
        padded = raw + "=" * (-len(raw) % 4)
        payload = json.loads(
            base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8")
        )
        if int(payload.get("exp", 0)) < int(time.time()):
            return None
        return payload
    except Exception:
        return None


def sanitize_csv_cell(value: object) -> str:
    """Prevent CSV/spreadsheet formula injection (=, +, -, @, tab, CR)."""
    text = "" if value is None else str(value)
    if text and text[0] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + text
    return text


class SlidingWindowRateLimiter:
    def __init__(self, max_requests: int = 30, window_seconds: int = 60) -> None:
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self._hits: Dict[str, Deque[float]] = defaultdict(deque)

    def allow(self, key: str) -> bool:
        now = time.monotonic()
        cutoff = now - self.window_seconds
        bucket = self._hits[key]
        while bucket and bucket[0] < cutoff:
            bucket.popleft()
        if len(bucket) >= self.max_requests:
            return False
        bucket.append(now)
        return True
