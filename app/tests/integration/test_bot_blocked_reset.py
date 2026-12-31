from datetime import UTC, datetime

from app.bootstrap import Container
from app.domain.campus.campus import Campus
from app.domain.user.user import User
from app.domain.verification.method import VerificationMethod

import pytest


async def _blocked(
    container: Container, campus: Campus, telegram_id: int | None
) -> User:
    users = container.user_service
    await users.upsert(
        User(login="mover", campus=campus, is_verified=True, telegram_id=telegram_id)
    )
    await container.mongo.users().update_one(
        {"nickname": "mover"}, {"$set": {"bot_blocked_at": datetime.now(UTC)}}
    )
    user = await users.get_by_nickname("mover")
    assert user
    return user


@pytest.mark.parametrize("path", ["verify", "link", "migrate"])
async def test_new_telegram_account_drops_the_old_block(
    container: Container, campus: Campus, path: str
) -> None:
    users = container.user_service
    user = await _blocked(container, campus, None if path == "link" else 1)

    if path == "link":
        assert await users.link_telegram(str(user.id), 2)
    elif path == "migrate":
        await users.migrate_telegram_id(str(user.id), 2)
    else:
        await container.verification_service.complete(
            user, VerificationMethod.MIGRATION_OTP, 2
        )

    stored = await users.get_by_nickname("mover")
    assert stored and stored.telegram_id == 2 and stored.bot_blocked_at is None


async def test_reverifying_the_same_account_keeps_the_block(
    container: Container, campus: Campus
) -> None:
    user = await _blocked(container, campus, 1)

    await container.verification_service.complete(user, VerificationMethod.EMAIL_OTP, 1)

    stored = await container.user_service.get_by_nickname("mover")
    assert stored and stored.bot_blocked_at
