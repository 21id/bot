"""The Telegram side of an account deletion."""

import asyncio
from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import AsyncMock

from aiogram.exceptions import (
    TelegramBadRequest,
    TelegramForbiddenError,
    TelegramNetworkError,
    TelegramRetryAfter,
)
from aiogram.methods import SendMessage
from app.bootstrap import Container
from app.bot.workers import account_deletion

import pytest

METHOD = SendMessage(chat_id=1, text="x")


async def queue(container: Container, **fields: object) -> None:
    await container.mongo.db["account_deletions"].insert_one(
        {
            "_id": "job",
            "status": "running",
            "bot": "waiting",
            "language": "ru",
            "telegram_id": 42,
            "posts": [{"chat_id": -1, "message_id": 7}],
            "requested_at": datetime.now(UTC),
            **fields,
        }
    )


async def job(container: Container) -> dict[str, Any]:
    row = await container.mongo.db["account_deletions"].find_one({"_id": "job"})
    assert row
    return dict(row)


async def test_removes_posts_and_says_goodbye_once(container: Container) -> None:
    await queue(container)
    bot = AsyncMock()
    assert await account_deletion.process_next(container, bot)
    bot.delete_message.assert_awaited_once_with(-1, 7)
    bot.send_message.assert_awaited_once_with(42, account_deletion.FAREWELL["ru"])
    assert (await job(container))["bot"] == "done"
    assert not await account_deletion.process_next(container, bot)


async def test_overwrites_a_post_that_cannot_be_deleted(
    container: Container,
) -> None:
    await queue(container, telegram_id=None)
    bot = AsyncMock()
    bot.delete_message.side_effect = TelegramBadRequest(METHOD, "too old")
    assert await account_deletion.process_next(container, bot)
    bot.edit_message_text.assert_awaited_once_with(
        account_deletion.REMOVED["ru"], chat_id=-1, message_id=7, reply_markup=None
    )
    bot.send_message.assert_not_awaited()


async def test_a_network_failure_leaves_the_job_for_a_retry(
    container: Container,
) -> None:
    await queue(container)
    bot = AsyncMock()
    bot.delete_message.side_effect = TelegramNetworkError(METHOD, "offline")
    with pytest.raises(TelegramNetworkError):
        await account_deletion.process_next(container, bot)
    assert (await job(container))["bot"] == "waiting"


@pytest.mark.parametrize("failure", [TelegramForbiddenError(METHOD, "kicked"), None])
async def test_a_post_out_of_reach_does_not_block_the_job(
    container: Container, failure: Exception | None
) -> None:
    await queue(container, language="xx")
    bot = AsyncMock()
    bot.delete_message.side_effect = failure or TelegramBadRequest(METHOD, "gone")
    bot.edit_message_text.side_effect = TelegramBadRequest(METHOD, "gone")
    bot.send_message.side_effect = TelegramForbiddenError(METHOD, "blocked")
    assert await account_deletion.process_next(container, bot)
    assert bot.edit_message_text.await_count == (0 if failure else 1)
    assert (await job(container))["bot"] == "done"


async def test_a_flood_wait_is_retried_after_the_lease(container: Container) -> None:
    await queue(container)
    bot = AsyncMock()
    bot.send_message.side_effect = TelegramRetryAfter(METHOD, "slow down", 30)
    with pytest.raises(TelegramRetryAfter):
        await account_deletion.process_next(container, bot)
    # Still claimed: nobody else takes it until the lease runs out.
    assert not await account_deletion.process_next(container, bot)
    await container.mongo.db["account_deletions"].update_one(
        {"_id": "job"},
        {"$set": {"bot_claimed_at": datetime.now(UTC) - timedelta(hours=1)}},
    )
    bot.send_message.side_effect = None
    assert await account_deletion.process_next(container, bot)
    assert (await job(container))["bot"] == "done"


async def test_the_worker_reports_a_failure_and_goes_on(
    container: Container, monkeypatch: pytest.MonkeyPatch
) -> None:
    outcomes = [True, RuntimeError("boom"), False, asyncio.CancelledError()]
    step = AsyncMock(side_effect=outcomes)
    reported: list[Exception] = []
    monkeypatch.setattr(account_deletion, "process_next", step)
    monkeypatch.setattr("asyncio.sleep", AsyncMock())
    monkeypatch.setattr("sentry_sdk.capture_exception", reported.append)
    with pytest.raises(asyncio.CancelledError):
        await account_deletion.run(container, AsyncMock())
    assert step.await_count == len(outcomes)
    assert [str(e) for e in reported] == ["boom"]
