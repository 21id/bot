from dataclasses import dataclass, field
from datetime import datetime, timedelta, UTC
from typing import Any, Literal

from app.domain.user.user import User
from app.infrastructure.mongodb.repositories.notification import NotificationRepository

from bson import ObjectId

NotificationDirection = Literal["send", "receive"]
ActionKind = Literal["notify", "request_contact", "share_contact"]
ContactKind = Literal["telegram", "phone", "other"]
ReportResult = Literal["duplicate", "reported", "paused"]

CONTACT_KINDS: tuple[ContactKind, ...] = ("telegram", "phone", "other")
# Matches the web's limit on POST /api/students/{nickname}/actions
DAILY_ACTIONS = 20
DAY = timedelta(days=1)
REPORT_LIMIT = 3
REPORT_WINDOW = timedelta(hours=24)


@dataclass
class Contacts:
    """Contacts one student is allowed to see about another."""

    telegram: str | None = None
    phone: str | None = None
    other: list[tuple[str, str]] = field(default_factory=list)


@dataclass
class Visibility:
    """What one viewer may see of a student."""

    searchable: bool
    telegram_linkable: bool
    contacts: Contacts


def _shared(profile: dict[str, Any], kind: ContactKind) -> bool:
    """Apply the default visibility: Telegram open, everything else private."""
    default = "students" if kind == "telegram" else "nobody"
    sharing: dict[str, str] = profile.get("contact_sharing") or {}
    return sharing.get(kind, default) == "students"


class NotificationService:
    """Peer notifications and the rules that protect their recipients."""

    def __init__(self, repo: NotificationRepository) -> None:
        """Initialize with the peer repository."""
        self.repo = repo

    async def create(
        self,
        action_id: str,
        kind: ActionKind,
        from_user_id: str,
        to_user_id: str,
        community_id: str | None = None,
    ) -> dict[str, Any] | None:
        """Record an action already being delivered; None when it is a repeat."""
        action = {
            "_id": action_id,
            "kind": kind,
            "from_user_id": ObjectId(from_user_id),
            "to_user_id": ObjectId(to_user_id),
            "community_id": community_id,
            # Not "pending": the queue worker must not deliver it a second time
            "status": "processing",
            "created_at": datetime.now(UTC),
        }
        return action if await self.repo.insert_action(action) else None

    async def visibility(
        self,
        viewer_id: str,
        student: User,
        *,
        private: bool = True,
        explicit_share: bool = False,
    ) -> Visibility:
        """Decide what one student may see of another.

        Every surface asks here. A block in either direction hides contacts and
        the Telegram link; a group never gets contacts.
        """
        owner_id = str(student.id)
        own = viewer_id == owner_id
        blocked = not own and (
            await self.repo.is_blocked(owner_id, viewer_id)
            or await self.repo.is_blocked(viewer_id, owner_id)
        )
        profile = await self.repo.profile(owner_id)
        contacts = Contacts()
        if private and not blocked:
            if explicit_share or _shared(profile, "telegram"):
                contacts.telegram = student.telegram_username
            if explicit_share or _shared(profile, "phone"):
                # An emptied web field must not bring the old number back
                phone = profile.get("phone_number", student.phone_number)
                contacts.phone = phone or None
            if explicit_share or _shared(profile, "other"):
                contacts.other = [
                    (item["label"], item["value"])
                    for item in (profile.get("contacts") or {}).get("other", [])
                ]
        return Visibility(
            searchable=await self.is_searchable(owner_id),
            telegram_linkable=own or (not blocked and _shared(profile, "telegram")),
            contacts=contacts,
        )

    async def sharing(self, user_id: str) -> dict[ContactKind, bool]:
        """Return which contact kinds other students see."""
        profile = await self.repo.profile(user_id)
        return {kind: _shared(profile, kind) for kind in CONTACT_KINDS}

    async def set_sharing(self, user_id: str, kind: ContactKind, shared: bool) -> None:
        """Show one contact kind to students, or to nobody."""
        await self.repo.set_sharing(user_id, kind, "students" if shared else "nobody")

    async def app_notices(self, user_id: str) -> bool:
        """Return whether apps may send this student notices."""
        user = await self.repo.user(user_id)
        return bool(user and user.get("app_invites_opt_in"))

    async def set_app_notices(self, user_id: str, enabled: bool) -> None:
        """Store the app notification preference."""
        await self.repo.set_app_notices(user_id, enabled)

    async def bot_blocked(self, user_id: str) -> bool:
        """Check whether the student blocked the bot."""
        user = await self.repo.user(user_id)
        return bool(user and user.get("bot_blocked_at"))

    async def is_searchable(self, user_id: str) -> bool:
        """Check whether the student may appear in search."""
        return bool(await self.repo.searchable_ids([user_id]))

    async def find_by_username(self, username: str) -> str | None:
        """Return the id stored with a username; check visibility before use."""
        user = await self.repo.by_username(username)
        return str(user["_id"]) if user else None

    async def over_daily_limit(self, sender_id: str, reserved: int) -> bool:
        """Count bot and web actions of the last day plus reserved slots."""
        return await self.repo.actions_since(sender_id, DAY) + reserved > DAILY_ACTIONS

    async def requeue(self, action_id: str) -> None:
        """Return an action to the queue."""
        await self.repo.requeue_action(action_id)

    async def report(
        self,
        reporter_id: str,
        sender_id: str,
        action_id: str,
        app_id: str | None = None,
    ) -> ReportResult:
        """Record one report and pause the sender at the third distinct reporter."""
        source = "app" if app_id else "peer"
        if not await self.repo.add_report(
            reporter_id, sender_id, source, app_id, action_id
        ):
            return "duplicate"
        if await self.repo.reporters(sender_id, REPORT_WINDOW) < REPORT_LIMIT:
            return "reported"
        if await self.repo.is_paused(sender_id):
            return "reported"
        await self.repo.pause(sender_id, "mass_reports")
        return "paused"

    async def claim(self) -> dict[str, Any] | None:
        """Take the next queued action."""
        return await self.repo.claim_action()

    async def finish(self, action_id: str, status: str, error_code: str | None) -> None:
        """Record how an action ended."""
        await self.repo.finish_action(action_id, status, error_code)

    async def get_action(
        self, action_id: str, to_user_id: str
    ) -> dict[str, Any] | None:
        """Return an action addressed to this student."""
        return await self.repo.get_action(action_id, to_user_id)

    async def mark_once(self, action_id: str, to_user_id: str, field: str) -> bool:
        """Mark an action; true only the first time."""
        return await self.repo.mark_once(action_id, to_user_id, field)

    async def unmark(self, action_id: str, field: str) -> None:
        """Undo a mark whose effect did not happen."""
        await self.repo.unmark(action_id, field)

    async def delegated(
        self, message_id: str, to_user_id: str
    ) -> dict[str, Any] | None:
        """Return an app message addressed to this student."""
        return await self.repo.delegated(message_id, to_user_id)

    async def is_paused(self, sender_id: str) -> bool:
        """Check for a report pause."""
        return await self.repo.is_paused(sender_id)

    async def resolve(self, sender_id: str, resolved_by: str) -> None:
        """Lift a report pause."""
        await self.repo.resolve(sender_id, resolved_by)

    async def is_blocked(
        self, user_id: str, sender_id: str, app_id: str | None = None
    ) -> bool:
        """Check whether the student blocked this sender or app."""
        return await self.repo.is_blocked(user_id, sender_id, app_id)

    async def block(self, user_id: str, kind: str, blocked_id: str) -> None:
        """Block a student or an app."""
        await self.repo.block(user_id, kind, blocked_id)

    async def set_bot_blocked(self, telegram_id: int, blocked: bool) -> None:
        """Remember whether the bot can message this student."""
        await self.repo.set_bot_blocked(telegram_id, blocked)

    async def searchable_ids(self, user_ids: list[str]) -> set[str]:
        """Return which students may appear in search."""
        return await self.repo.searchable_ids(user_ids)

    async def tribe(self, user_id: str, campus: str) -> str | None:
        """Return the student's tribe name."""
        return await self.repo.tribe(user_id, campus)

    async def community_title(self, community_id: str) -> str | None:
        """Return a community's title."""
        return await self.repo.community_title(community_id)
