from datetime import datetime, UTC
from typing import Literal

from app.infrastructure.mongodb.repositories.notification import NotificationRepository

NotificationDirection = Literal["send", "receive"]
NotificationOutcome = Literal[
    "self",
    "target_unavailable",
    "sender_restricted",
    "recipient_muted",
    "rate_limited",
    "delivered",
    "delivery_failed",
]


class NotificationService:
    """Record notification requests and outcomes using stable 21ID user IDs."""

    def __init__(self, repo: NotificationRepository) -> None:
        """Initialize notification request logging."""
        self.repo = repo

    async def log_request(
        self,
        request_id: str,
        sender_id: str,
        recipient_nickname: str,
        recipient_id: str | None,
    ) -> bool:
        """Record the request before a delivery attempt."""
        return await self.repo.insert(
            {
                "_id": request_id,
                "sender_id": sender_id,
                "recipient_nickname": recipient_nickname,
                "recipient_id": recipient_id,
                "created_at": datetime.now(UTC),
                "status": "requested",
            }
        )

    async def finish(self, request_id: str, outcome: NotificationOutcome) -> None:
        """Record the final outcome after handling the request."""
        await self.repo.finish(request_id, outcome)
