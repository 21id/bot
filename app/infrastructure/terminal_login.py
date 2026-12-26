import os
import re
from datetime import UTC, datetime
from hashlib import sha256
from typing import Any

from app.infrastructure.mongodb.client import MongoClient

_UUID = r"[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}"
_LINK = re.compile(
    r"https://(?P<host>[A-Za-z0-9.-]+(?::\d+)?)/auth/scan#(?P<uuid>" + _UUID + r")"
)
_PREFIX = re.compile(r"[0-9a-f]{32}")


def canonical_host() -> str:
    """Return the host of the configured public terminal origin."""
    origin = os.environ.get("TERMINAL_PUBLIC_ORIGIN", "https://auth.21id.uz")
    return origin.removeprefix("https://").rstrip("/")


def parse_link(text: str) -> str | None:
    """Return the lowercase UUID of a canonical terminal link; never fetches the URL."""
    match = _LINK.fullmatch(text.strip())
    if not match or match["host"].lower() != canonical_host().lower():
        return None
    return match["uuid"]


def scan_digest(token: str) -> str:
    """Return the storage digest of a terminal UUID."""
    return sha256(token.encode()).hexdigest()


class TerminalLogins:
    """Telegram side of the terminal sign-in records shared in `auth_qr`."""

    def __init__(self, mongo: MongoClient) -> None:
        """Bind the shared auth_qr collection."""
        self.records = mongo.db["auth_qr"]

    @staticmethod
    def _pending(scan: dict[str, Any]) -> dict[str, Any]:
        return {
            "purpose": "terminal",
            "state": "pending",
            "expires_at": {"$gt": datetime.now(UTC)},
            **scan,
        }

    async def preview(self, token: str) -> tuple[dict[str, Any], str] | None:
        """Return the pending request and its callback handle, if still live."""
        digest = scan_digest(token)
        record = await self.records.find_one(
            self._pending({"scan": digest}),
            {
                "_id": 0,
                "name": 1,
                "domain": 1,
                "expires_at": 1,
                "ip": 1,
                "device": 1,
                "city": 1,
                "country": 1,
            },
        )
        return (record, digest[:32]) if record else None

    async def decide(
        self, handle: str, telegram_id: int, subject: str, approve: bool
    ) -> bool:
        """Atomically approve or deny a live request on behalf of a verified student."""
        if not _PREFIX.fullmatch(handle):
            return False
        decision: dict[str, Any] = {"state": "denied"}
        if approve:
            decision = {
                "state": "approved",
                "subject": subject,
                "telegram_id": telegram_id,
            }
        result = await self.records.update_one(
            self._pending({"scan": {"$regex": f"^{handle}"}}), {"$set": decision}
        )
        return result.modified_count == 1
