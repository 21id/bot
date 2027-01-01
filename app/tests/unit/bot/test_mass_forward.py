from unittest.mock import AsyncMock

from app.domain.mass_forward.delivery import deliver

import pytest
from aiogram.exceptions import TelegramForbiddenError, TelegramRetryAfter
from aiogram.methods import ForwardMessage


async def _nosleep(_):
    return None


@pytest.mark.asyncio
async def test_retry_after_waits_and_retries_same_recipient():
    sleeps: list[float] = []

    async def sleep(seconds):
        sleeps.append(seconds)

    calls: list[int] = []

    async def forward(telegram_id):
        calls.append(telegram_id)
        if len(calls) == 1:
            raise TelegramRetryAfter(ForwardMessage, "flood", 7)

    report = await deliver([1, 2], forward, interval=0.5, sleep=sleep)
    assert calls == [1, 1, 2]
    assert (report.sent, report.retries, report.failed) == (2, 1, 0)
    assert 7 in sleeps and sleeps.count(0.5) == 2


@pytest.mark.asyncio
async def test_blocked_users_and_duplicates_do_not_stop_delivery():
    async def forward(telegram_id):
        if telegram_id == 1:
            raise TelegramForbiddenError(ForwardMessage, "blocked")

    spy = AsyncMock(side_effect=forward)
    report = await deliver([1, 2, 2, 3], spy, sleep=_nosleep)
    assert spy.await_count == 3
    assert (report.sent, report.unreachable, report.failed) == (2, 1, 0)


@pytest.mark.asyncio
async def test_persistent_rate_limit_gives_up_after_max_attempts():
    spy = AsyncMock(side_effect=TelegramRetryAfter(ForwardMessage, "flood", 1))
    report = await deliver([1], spy, max_attempts=3, sleep=_nosleep)
    assert spy.await_count == 3
    assert (report.sent, report.failed) == (0, 1)
