import asyncio
from datetime import UTC, datetime, timedelta
from typing import Any

import sentry_sdk

from app.domain.campus.campus import Campus
from app.domain.user.service import UserService
from app.domain.user.user import User
from app.infrastructure.mongodb.repositories.community import CommunityRepository
from app.infrastructure.s21.v1.client import S21APIClient

REFRESH_TTL = timedelta(hours=24)
PLATFORM_TIMEOUT_SECONDS = 10


class SyncError(Exception):
    """A student could not be refreshed; `code` is safe to store and show."""

    def __init__(self, code: str) -> None:
        """Keep only the error code, never platform details."""
        super().__init__(code)
        self.code = code


def snapshot(user: User) -> dict[str, Any]:
    """Return the platform values tracked for a student."""
    return {
        "campus": user.campus.short_name if user.campus else None,
        "wave_name": user.wave_name,
        "parallel": user.parallel,
    }


class StudentSync:
    """Refresh stored students from the School 21 Platform."""

    def __init__(
        self,
        users: UserService,
        school: S21APIClient,
        activity: CommunityRepository,
    ) -> None:
        """Bind the user storage, platform client and ID card queue."""
        self.users = users
        self.school = school
        self.activity = activity

    async def sync(self, user: User) -> tuple[User, dict[str, Any], dict[str, Any]]:
        """Fetch and store platform data; return the user with before and after.

        Raises:
            SyncError: The account is not a student's, the platform failed or no
                longer knows the student.
        """
        if user.is_staff:
            raise SyncError("not_a_student")
        try:
            async with asyncio.timeout(PLATFORM_TIMEOUT_SECONDS):
                student = await self.school.get_student_by_nickname(user.nickname)
        except Exception as e:
            raise SyncError("platform_unavailable") from e
        if student is None or student.login.lower() != user.nickname.lower():
            raise SyncError("student_not_found")

        campus = Campus(**student.campus.model_dump())
        # Blocked students come without wave and track: keep the known ones
        updated = user.model_copy(
            update={
                "campus": campus,
                "wave_name": student.className or user.wave_name,
                "parallel": student.parallelName or user.parallel,
                "school_synced_at": datetime.now(UTC),
            }
        )
        await self.users.store_school_data(
            str(user.id),
            {
                "campus": campus.model_dump(),
                "wave_name": updated.wave_name,
                "parallel": updated.parallel,
                "school_synced_at": updated.school_synced_at,
            },
        )
        before, after = snapshot(user), snapshot(updated)
        # The ID card shows campus and wave
        if any(before[key] != after[key] for key in ("campus", "wave_name")):
            await self.activity.request_id_refresh(str(user.id))
        return updated, before, after

    async def refresh(self, user: User) -> User:
        """Refresh a snapshot older than a day; keep old values on failure."""
        if user.is_staff:
            return user
        if (
            user.school_synced_at
            and datetime.now(UTC) - user.school_synced_at < REFRESH_TTL
        ):
            return user
        try:
            updated, _, _ = await self.sync(user)
        except SyncError as e:
            sentry_sdk.add_breadcrumb(
                message=f"student refresh failed: {e.code}", level="warning"
            )
            return user
        return updated
