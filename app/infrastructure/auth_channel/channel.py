import json
import time
from typing import Any, Literal

from app.domain.auth_request.models import AuthOutcome
from app.domain.auth_request.signing import sign

from redis.asyncio import Redis

REQUESTS_STREAM = "21id:auth:requests"
RESULTS_STREAM = "21id:auth:results"
GROUP = "bot"


def push_key(attempt_id: str) -> str:
    """Redis key with push state (telegram_id, numbers), TTL = expires_at."""
    return f"aa:push:{attempt_id}"


def done_key(attempt_id: str) -> str:
    """Redis key marking a push as handled (tap or expiry), TTL = expires_at."""
    return f"aa:done:{attempt_id}"


def sent_key(attempt_id: str, kind: str) -> str:
    """Redis key marking a request as delivered once (stream redelivery)."""
    return f"aa:sent:{attempt_id}:{kind}"


class AuthChannel:
    """Redis Streams channel to auth-api (contract bot-auth-channel v1/v2)."""

    def __init__(self, redis: Redis, secret: str) -> None:
        """Initialize channel with shared HMAC secret."""
        if len(secret.encode()) < 32:
            raise Exception("AUTH_CHANNEL_SECRET must be at least 32 bytes")
        self.redis = redis
        self.secret = secret

    async def emit(
        self,
        attempt_id: str,
        outcome: AuthOutcome,
        chosen: int | None = None,
        *,
        version: int = 1,
        consent: Literal["granted", "denied", "page"] | None = None,
        granted_scopes: list[str] | None = None,
    ) -> None:
        """Publish a signed result to the results stream.

        Version 2 answers a v2 push and carries the consent decision.
        """
        payload: dict[str, Any] = {
            "v": version,
            "attempt_id": attempt_id,
            "outcome": outcome.value,
            "chosen": chosen,
            "at": int(time.time()),
        }
        if version > 1:
            payload["consent"] = consent
            payload["granted_scopes"] = granted_scopes or []
        payload["sig"] = sign(payload, self.secret)
        await self.redis.xadd(
            RESULTS_STREAM,
            {"data": json.dumps(payload, ensure_ascii=False)},
            maxlen=10000,
            approximate=True,
        )
