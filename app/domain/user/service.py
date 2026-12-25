from datetime import datetime, UTC
from typing import Any, AsyncGenerator

from app.domain.notification.service import NotificationDirection
from app.domain.user.errors import DuplicateUserError
from app.domain.user.user import User
from app.domain.verification.method import VerificationMethod
from app.domain.verification.record import VerificationRecord
from app.infrastructure.mongodb.repositories.user import UserRepository

from pymongo.errors import DuplicateKeyError


class UserService:
    """Users service."""

    def __init__(self, repo: UserRepository | None) -> None:
        """Initialize User Service."""
        # Params check
        if repo is None:
            raise ValueError("User Repository is required")

        self.repo = repo

    async def get_by_telegram_id(self, telegram_id: int) -> User | None:
        """Get user by his Telegram id."""
        document = await self.repo.get_by_telegram_id(telegram_id)

        user = None
        if document:
            user = User(**document)

        return user

    async def linked_telegram_ids(self) -> list[int]:
        """Return Telegram ids of every user with a linked account."""
        return await self.repo.linked_telegram_ids()

    async def get_by_nickname(self, nickname: str) -> User | None:
        """Get user by his Platform's nickname."""
        document = await self.repo.get_by_nickname(nickname)

        user = None
        if document:
            user = User(**document)

        return user

    async def get_by_id(self, user_id: str) -> User | None:
        """Get a user by their 21ID subject."""
        document = await self.repo.get_by_id(user_id)
        return User(**document) if document else None

    async def link_telegram(self, user_id: str, telegram_id: int) -> bool:
        """Link a verified account if both the subject and Telegram ID are free."""
        try:
            result = await self.repo.update(
                user_id,
                {
                    "$set": {"telegram_id": telegram_id},
                    # A block of the previous account says nothing about this one
                    "$unset": {"bot_blocked_at": ""},
                },
                conditions={"is_verified": True, "telegram_id": None},
            )
        except DuplicateKeyError:
            return False
        return result.modified_count == 1

    async def verify_school_email(self, user: User) -> User | None:
        """Record web email verification while preserving any verified user."""
        record = VerificationRecord(method=VerificationMethod.EMAIL_OTP)
        user.is_verified = True
        user.search_enabled_at = record.verified_at
        user.verified_at = record.verified_at
        user.telegram_id = None
        user.verifications = [record]

        stored = await self.get_by_nickname(user.nickname)
        if not stored:
            try:
                await self.upsert(user)
            except DuplicateUserError:
                pass
            stored = await self.get_by_nickname(user.nickname)
        if stored and not stored.is_verified:
            await self.repo.update(
                stored.id,
                {
                    "$set": {
                        "campus": user.campus.model_dump(),
                        "wave_name": user.wave_name,
                        "parallel": user.parallel,
                        "is_verified": True,
                        "verified_at": record.verified_at,
                        "search_enabled_at": record.verified_at,
                        "school_status": user.school_status,
                        "school_synced_at": user.school_synced_at,
                    },
                    "$unset": {
                        "telegram_id": "",
                        "bot_blocked_at": "",
                        "invite_otp": "",
                        "invite_expires_at": "",
                        "migration_attempts": "",
                    },
                    "$push": {"verifications": record.model_dump()},
                },
                conditions={"is_verified": {"$ne": True}},
            )
            stored = await self.get_by_nickname(user.nickname)
        return stored

    async def get_by_invite_otp(self, invite_otp: str) -> User | None:
        """Get user by invitation OTP."""
        document = await self.repo.get_by_invite_otp(invite_otp)

        user = None
        if document:
            user = User(**document)
            # Expired invites are treated as non-existent
            expires_at = user.invite_expires_at
            if expires_at and expires_at < datetime.now(UTC):
                user = None

        return user

    async def telegram_id_taken(
        self, telegram_id: int, exclude_user_id: str | None = None
    ) -> bool:
        """Check if Telegram ID is linked to another user."""
        document = await self.repo.get_by_telegram_id(telegram_id)
        if not document:
            return False
        return str(document["_id"]) != str(exclude_user_id)

    async def search_by_nickname(
        self, partial_nickname: str, limit: int = 20
    ) -> AsyncGenerator[User | None, None]:
        """Searching user by his Platform's nickname."""
        cursor = self.repo.search_by_nickname(partial_nickname, limit=limit)

        async for document in cursor:
            if document:
                user = User(**document)
                yield user

    async def upsert(self, user: User, user_uuid: str | None = None) -> None:
        """Upsert user."""
        user_data = user.model_dump()

        # If ID is present - removing it
        if user_uuid or user_data.get("id") or user_data.get("_id"):
            if not user_uuid:
                user_uuid = user_data.get("id") or user_data.get("_id")
            # TODO: user_data = user.model_dump(exclude={"created_at", "id"}) doesn't
            #  exclude, WTF?
            # Manually excluding some values
            user_data.pop("id", None)
            user_data.pop("_id", None)
            user_data.pop("created_at", None)
            user_data.pop("communities", None)
            user_data.pop("telegram_username", None)
            user_data.pop("notification_send_paused_until", None)
            user_data.pop("notification_receive_paused_until", None)
            # Owned by their own targeted updates; a stale model must not win
            for field in (
                "school_status",
                "school_synced_at",
                "bot_blocked_at",
                "search_notice_sent_at",
                "search_enabled_at",
            ):
                user_data.pop(field, None)

        try:
            result = await self.repo.upsert_by_uuid(user_data, user_uuid)
        except DuplicateKeyError as e:
            raise DuplicateUserError(support_details=str(e.details)) from e

        # Return upsert status
        if not result.acknowledged:
            raise Exception("Could not upsert user in database")

    async def verify(self, user: User, record: VerificationRecord) -> None:
        """Mark stored user verified, linking record's Telegram ID.

        Args:
            user: Stored user.
            record: Completed verification, appended to user's verifications.
        """
        conditions: dict[str, object] = {}
        searchable: dict[str, datetime] = {}
        if not user.is_verified:
            # New registrations are searchable at once; existing students wait
            # for their notice
            searchable["search_enabled_at"] = record.verified_at
        unset = {"invite_otp": "", "migration_attempts": ""}
        if (
            user.telegram_id != record.telegram_id
            or record.method == VerificationMethod.MIGRATION_OTP
        ):
            unset["telegram_username"] = ""
            unset["bot_blocked_at"] = ""
        if record.method == VerificationMethod.MIGRATION_OTP:
            conditions["telegram_id"] = user.telegram_id
        else:
            conditions["$or"] = [
                {"is_verified": {"$ne": True}},
                {"telegram_id": record.telegram_id},
            ]
        try:
            result = await self.repo.update(
                user.id,
                {
                    "$unset": unset,
                    "$set": {
                        "is_verified": True,
                        "verified_at": record.verified_at,
                        "telegram_id": record.telegram_id,
                        **searchable,
                    },
                    "$push": {"verifications": record.model_dump()},
                },
                conditions=conditions,
            )
        except DuplicateKeyError as e:
            raise DuplicateUserError() from e

        # Return update status
        if not result.acknowledged:
            raise RuntimeError("Could not verify user in database")
        if not result.matched_count:
            raise DuplicateUserError()

    async def store_school_data(self, user_id: str, data: dict[str, Any]) -> None:
        """Save the latest platform snapshot of a student."""
        await self.repo.update(user_id, {"$set": data})

    async def set_language(self, user_id: str, language: str) -> None:
        """Persist the user's chosen locale to the database."""
        await self.repo.update(user_id, {"$set": {"language": language}})

    async def renew_invite(self, user: User) -> None:
        """Update only the invite on a still-unverified profile."""
        result = await self.repo.update(
            user.id,
            {
                "$set": {
                    "invite_otp": user.invite_otp,
                    "invite_expires_at": user.invite_expires_at,
                }
            },
            conditions={"is_verified": {"$ne": True}},
        )
        if not result.matched_count:
            raise DuplicateUserError()

    async def add_community(self, user_id: str, community_id: str) -> None:
        """Add a chat ID to the profile without duplicating membership."""
        await self.repo.update(user_id, {"$addToSet": {"communities": community_id}})

    async def remove_community(self, user_id: str, community_id: str) -> None:
        """Remove a chat ID from one profile."""
        await self.repo.update(user_id, {"$pull": {"communities": community_id}})

    async def remove_community_from_profiles(self, community_id: str) -> None:
        """Remove the deleted chat from every profile that references it."""
        await self.repo.remove_community(community_id)

    async def pause_notifications(
        self, user_id: str, direction: NotificationDirection, until: datetime | None
    ) -> None:
        """Pause sending or receiving notifications until the given time."""
        await self.repo.update(
            user_id, {"$set": {f"notification_{direction}_paused_until": until}}
        )

    async def update_telegram_username(self, user: User, username: str | None) -> None:
        """Keep Telegram username synchronized for a verified linked account."""
        normalized = username.lower() if username else None
        if (
            not user.is_verified
            or user.telegram_id is None
            or user.telegram_username == normalized
        ):
            return
        update = (
            {"$set": {"telegram_username": normalized}}
            if normalized
            else {"$unset": {"telegram_username": ""}}
        )
        await self.repo.update(
            user.id, update, conditions={"telegram_id": user.telegram_id}
        )

    async def migrate_telegram_id(self, user_id: str, new_tg_id: int) -> None:
        """Link 21ID account to a new Telegram ID (owner-initiated, no challenge)."""
        await self.repo.update(
            user_id,
            {
                "$set": {"telegram_id": new_tg_id, "is_verified": True},
                "$unset": {
                    "migration_attempts": "",
                    "telegram_username": "",
                    "bot_blocked_at": "",
                },
            },
        )
