import re
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from typing import Any, Literal

from app.domain.user.service import UserService
from app.domain.user.status import StudentStatus
from app.domain.user.user import User
from app.infrastructure.mongodb.client import MongoClient
from app.infrastructure.s21.v1.client import S21APIClient

from bson import ObjectId
from motor.motor_asyncio import AsyncIOMotorCollection
from pymongo import ReturnDocument


class WebAccounts:
    """Process student onboarding, Telegram linking and test invitation records."""

    def __init__(
        self, mongo: MongoClient, users: UserService, school: S21APIClient
    ) -> None:
        """Bind the shared Mongo collections and student services."""
        self.links = mongo.db["web_links"]
        self.onboarding = mongo.db["web_onboarding"]
        self.invites: AsyncIOMotorCollection[dict[str, Any]] = mongo.db[
            "web_test_invites"
        ]
        self.users = users
        self.school = school

    async def redeem_link(self, token: str, telegram_id: int) -> bool:
        """Consume a live link once and attach Telegram to its verified subject."""
        if not re.fullmatch(r"[A-Za-z0-9_-]{43}", token):
            return False
        if await self.users.telegram_id_taken(telegram_id):
            return False

        link = await self.links.find_one_and_delete(
            {
                "_id": sha256(token.encode("ascii")).hexdigest(),
                "expires_at": {"$gt": datetime.now(UTC)},
            },
            projection={"subject": 1},
        )
        if not link or not isinstance(link.get("subject"), ObjectId):
            return False
        return await self.users.link_telegram(str(link["subject"]), telegram_id)

    async def onboard_next(self) -> ObjectId | None:
        """Create or recover the verified student for one pending email proof.

        Returns the subject of the student who became ready.
        """
        now = datetime.now(UTC)
        request = await self.onboarding.find_one_and_update(
            {
                "status": "pending",
                "expires_at": {"$gt": now},
                "$or": [
                    {"next_attempt_at": {"$exists": False}},
                    {"next_attempt_at": {"$lte": now}},
                ],
            },
            {"$set": {"next_attempt_at": now + timedelta(seconds=30)}},
            sort=[("created_at", 1)],
            return_document=ReturnDocument.AFTER,
        )
        if not request:
            return None

        nickname = request.get("nickname")
        user = None
        if isinstance(nickname, str) and re.fullmatch(r"[a-z]{1,8}", nickname):
            student = await self.school.get_student_by_nickname(nickname)
            if (
                student is not None
                and student.status != StudentStatus.BLOCKED
                and student.login.lower() == nickname
            ):
                user = await self.users.verify_school_email(
                    User(
                        **{**student.model_dump(), "login": nickname},
                        is_verified=True,
                        school_synced_at=now,
                    )
                )

        outcome: dict[str, str | ObjectId] = {"status": "failed"}
        if user and user.id and user.is_verified:
            outcome = {"status": "ready", "subject": ObjectId(user.id)}
        await self.onboarding.update_one(
            {"_id": request["_id"], "status": "pending"},
            {"$set": outcome, "$unset": {"next_attempt_at": ""}},
        )
        subject = outcome.get("subject")
        return subject if isinstance(subject, ObjectId) else None

    async def claim_test_invite(self) -> dict[str, Any] | None:
        """Reserve one pending invitation for delivery, with retry after a minute."""
        now = datetime.now(UTC)
        return await self.invites.find_one_and_update(
            {
                "status": "pending",
                "notified_at": {"$exists": False},
                "expires_at": {"$gt": now},
                "$or": [
                    {"next_attempt_at": {"$exists": False}},
                    {"next_attempt_at": {"$lte": now}},
                ],
            },
            {"$set": {"next_attempt_at": now + timedelta(minutes=1)}},
            sort=[("created_at", 1)],
            return_document=ReturnDocument.AFTER,
        )

    async def mark_invite_notified(self, invite_id: str) -> None:
        """Record that Telegram delivered the invitation."""
        await self.invites.update_one(
            {"_id": invite_id},
            {
                "$set": {"notified_at": datetime.now(UTC)},
                "$unset": {"next_attempt_at": ""},
            },
        )

    async def answer_test_invite(
        self,
        invite_id: str,
        telegram_id: int,
        decision: Literal["accepted", "declined"],
    ) -> bool:
        """Accept one pending answer from its intended student's Telegram account."""
        user = await self.users.get_by_telegram_id(telegram_id)
        if not user or not user.id or not user.is_verified:
            return False
        now = datetime.now(UTC)
        result = await self.invites.update_one(
            {
                "_id": invite_id,
                "subject": ObjectId(user.id),
                "status": "pending",
                "expires_at": {"$gt": now},
            },
            {"$set": {"status": decision, "answered_at": now}},
        )
        return result.modified_count == 1
