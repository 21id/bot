import asyncio
from datetime import timedelta
from unittest.mock import AsyncMock

from app.bootstrap import Container
from app.bot.workers import search_notice

from aiogram.exceptions import TelegramForbiddenError, TelegramRetryAfter
from aiogram.methods import SendMessage


async def _students(container: Container, *ids: int) -> None:
    await container.mongo.users().insert_many(
        [{"nickname": f"s{i}", "is_verified": True, "telegram_id": i} for i in ids]
    )


async def _drain(container: Container, bot: AsyncMock) -> None:
    while True:
        await container.redis.delete("rl:search-notice")
        if not await search_notice.send_next(container, bot):
            return


async def test_campaign_does_not_start_by_itself(container: Container) -> None:
    await _students(container, 1)
    bot = AsyncMock()

    assert not await search_notice.send_next(container, bot)
    bot.send_message.assert_not_awaited()


async def test_interrupted_campaign_never_repeats_a_message(
    container: Container,
) -> None:
    await _students(container, 1, 2, 3)
    bot = AsyncMock()
    # The process dies while Telegram is handling the second message
    bot.send_message.side_effect = [None, asyncio.CancelledError(), None]
    await search_notice.start(container, 999)
    try:
        await _drain(container, bot)
    except asyncio.CancelledError:
        pass

    await search_notice.start(container, 999)
    await _drain(container, bot)

    recipients = [call.args[0] for call in bot.send_message.await_args_list]
    assert recipients == [1, 2, 3]
    cut = await container.mongo.users().find_one({"telegram_id": 2})
    assert cut and "search_enabled_at" not in cut
    sent = await container.mongo.users().find_one({"telegram_id": 1})
    assert sent
    assert sent["search_enabled_at"] - sent["search_notice_sent_at"] == timedelta(
        days=7
    )
    progress = await search_notice.progress(container)
    assert progress["status"] == "done"
    assert (progress["sent"], progress["unconfirmed"]) == (2, 1)


async def test_blocked_student_gets_no_search_fields(container: Container) -> None:
    await _students(container, 1)
    bot = AsyncMock()
    bot.send_message.side_effect = TelegramForbiddenError(
        method=SendMessage(chat_id=1, text="x"), message="blocked"
    )
    await search_notice.start(container, 999)
    await _drain(container, bot)

    user = await container.mongo.users().find_one({"telegram_id": 1})
    assert user and user["bot_blocked_at"]
    assert "search_enabled_at" not in user and "search_notice_sent_at" not in user
    bot.send_message.assert_awaited_once()


async def test_retry_after_holds_every_replica_for_the_full_delay(
    container: Container,
) -> None:
    await _students(container, 1)
    bot = AsyncMock()
    bot.send_message.side_effect = TelegramRetryAfter(
        method=SendMessage(chat_id=1, text="x"), message="flood", retry_after=600
    )
    await search_notice.start(container, 999)

    await search_notice.send_next(container, bot)

    assert 590 < await container.redis.ttl("rl:search-notice") <= 600
    assert not await search_notice.send_next(container, bot)
    bot.send_message.assert_awaited_once()
    assert (await search_notice.progress(container))["pending"] == 1
