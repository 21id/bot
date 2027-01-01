import hashlib
import hmac
import json
from typing import Any


def canonical(payload: dict[str, Any]) -> bytes:
    """Canonical payload: all fields but sig, sorted keys, compact UTF-8 JSON."""
    body = {k: v for k, v in payload.items() if k != "sig"}
    return json.dumps(
        body, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode("utf-8")


def sign(payload: dict[str, Any], secret: str) -> str:
    """Hex HMAC-SHA256 of the canonical payload."""
    return hmac.new(secret.encode(), canonical(payload), hashlib.sha256).hexdigest()


def verify(payload: dict[str, Any], secret: str) -> bool:
    """Constant-time check of payload's sig."""
    sig = payload.get("sig")
    if not isinstance(sig, str):
        return False
    return hmac.compare_digest(sig.encode(), sign(payload, secret).encode())
