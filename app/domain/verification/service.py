import json
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, cast

from app.domain.user.service import UserService
from app.domain.user.user import User
from app.domain.verification.method import VerificationMethod
from app.domain.verification.provider import VerificationProvider
from app.domain.verification.record import VerificationRecord
from app.infrastructure.mongodb.repositories.community import CommunityRepository

from redis.asyncio import Redis
from redis.exceptions import WatchError


@dataclass
class CheckResult:
    """Outcome of a challenge check.

    remaining = max_attempts - wrong responses; challenge is dropped once passed
    or remaining goes below zero.
    """

    passed: bool
    remaining: int
    bound_telegram_id: int | None = None


class VerificationService:
    """Runs verification challenges and records completed verifications."""

    def __init__(
        self,
        providers: list[VerificationProvider],
        redis: Redis,
        user_service: UserService,
        activity: CommunityRepository | None = None,
    ) -> None:
        """Initialize Verification Service."""
        self.providers = {provider.method: provider for provider in providers}
        self.redis = redis
        self.user_service = user_service
        self.activity = activity

    @staticmethod
    def _key(method: VerificationMethod, subject: str) -> str:
        """Redis key of a challenge.

        subject identifies who answers the challenge (e.g. Telegram id), it's
        not the 21ID identity.
        """
        return f"verif:{method}:{subject}"

    async def start(
        self,
        method: VerificationMethod,
        subject: str,
        nickname: str,
        context: dict[str, Any] | None = None,
    ) -> dict[str, Any] | None:
        """Start a challenge, replacing the previous one of the subject.

        Returns:
            Challenge state, or None if provider couldn't deliver it.
        """
        started_at = datetime.now(UTC)
        provider = self.providers[method]
        challenge = await provider.start(nickname, context or {})
        if challenge is None:
            return None

        state = {
            "challenge": challenge,
            "remaining": provider.max_attempts,
            "created_at": started_at.timestamp(),
        }
        await self.redis.set(
            self._key(method, subject), json.dumps(state), ex=provider.ttl
        )
        if self.activity and method == VerificationMethod.MIGRATION_OTP:
            await self.activity.migration_started(
                subject, subject.partition(":")[0], started_at, provider.ttl
            )
        return challenge

    async def get(
        self, method: VerificationMethod, subject: str
    ) -> dict[str, Any] | None:
        """Get active challenge state, or None if absent/expired."""
        raw = await self.redis.get(self._key(method, subject))
        state = await self._active_state(method, subject, raw)
        return cast(dict[str, Any], state["challenge"]) if state else None

    async def check(
        self, method: VerificationMethod, subject: str, response: str
    ) -> CheckResult | None:
        """Check response, counting wrong ones.

        Returns:
            Check result, or None if there is no active challenge.
        """
        key = self._key(method, subject)
        while True:
            async with self.redis.pipeline() as pipeline:
                try:
                    await pipeline.watch(key)
                    raw = await pipeline.get(key)
                    state = await self._active_state(method, subject, raw)
                    if state is None:
                        return None
                    passed = await self.providers[method].check(
                        state["challenge"], response
                    )
                    remaining = state["remaining"] - int(not passed)
                    pipeline.multi()  # type: ignore[no-untyped-call]
                    if passed or remaining < 0:
                        pipeline.delete(key)
                    else:
                        state["remaining"] = remaining
                        pipeline.set(key, json.dumps(state), keepttl=True)
                    await pipeline.execute()
                    return CheckResult(
                        passed=passed,
                        remaining=remaining,
                        bound_telegram_id=state["challenge"].get("telegram_id"),
                    )
                except WatchError:
                    # Another request updated or consumed the challenge.
                    continue

    async def cancel(self, method: VerificationMethod, subject: str) -> None:
        """Drop active challenge."""
        await self.redis.delete(self._key(method, subject))
        if self.activity and method == VerificationMethod.MIGRATION_OTP:
            await self.activity.migration_finished(subject, "cancelled")

    async def cancel_migration_before(self, subject: str, cutoff: datetime) -> None:
        """Remove an old migration challenge without touching its replacement."""
        key = self._key(VerificationMethod.MIGRATION_OTP, subject)
        while True:
            async with self.redis.pipeline() as pipeline:
                try:
                    await pipeline.watch(key)
                    raw = await pipeline.get(key)
                    if (
                        not raw
                        or json.loads(raw).get("created_at", 0) > cutoff.timestamp()
                    ):
                        return
                    pipeline.multi()  # type: ignore[no-untyped-call]
                    pipeline.delete(key)
                    await pipeline.execute()
                    return
                except WatchError:
                    continue

    async def _active_state(
        self, method: VerificationMethod, subject: str, raw: bytes | str | None
    ) -> dict[str, Any] | None:
        if not raw:
            return None
        state = cast(dict[str, Any], json.loads(raw))
        if self.activity and method == VerificationMethod.MIGRATION_OTP:
            initiated = datetime.fromtimestamp(state.get("created_at", 0), UTC)
            if await self.activity.student_cancelled(
                subject.partition(":")[0], "migration", initiated
            ):
                return None
        return state

    async def complete(
        self,
        user: User,
        method: VerificationMethod,
        telegram_id: int | None,
        details: dict[str, Any] | None = None,
    ) -> None:
        """Mark user verified, link telegram_id and store verification record.

        Creates the user if he isn't stored yet.
        """
        record = VerificationRecord(
            method=method, telegram_id=telegram_id, details=details
        )
        if user.id:
            await self.user_service.verify(user, record)
        user.telegram_id = telegram_id
        user.is_verified = True
        user.verified_at = record.verified_at

        if not user.id:
            # A new profile is built from live platform data and is searchable
            user.search_enabled_at = record.verified_at
            if user.school_status:
                user.school_synced_at = record.verified_at
            user.verifications.append(record)
            await self.user_service.upsert(user)
