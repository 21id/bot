import asyncio
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass

from aiogram.exceptions import (
    TelegramAPIError,
    TelegramBadRequest,
    TelegramForbiddenError,
    TelegramNetworkError,
    TelegramRetryAfter,
)

# Telegram's free broadcast limit is ~30 messages per second overall and
# 1 message per second per chat:
# https://core.telegram.org/bots/faq#my-bot-is-hitting-limits-how-do-i-avoid-this
# We stay below it with 20 messages per second, one message per recipient.
SEND_INTERVAL = 0.05
MAX_ATTEMPTS = 5


@dataclass
class DeliveryReport:
    """Outcome counters of one mass forward."""

    sent: int = 0
    unreachable: int = 0
    failed: int = 0
    retries: int = 0


async def deliver(
    recipients: Iterable[int],
    forward: Callable[[int], Awaitable[object]],
    *,
    interval: float = SEND_INTERVAL,
    max_attempts: int = MAX_ATTEMPTS,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
) -> DeliveryReport:
    """Forward to every distinct recipient, honoring Telegram's RetryAfter."""
    report = DeliveryReport()
    for telegram_id in dict.fromkeys(recipients):
        for attempt in range(1, max_attempts + 1):
            try:
                await forward(telegram_id)
                report.sent += 1
            except TelegramRetryAfter as error:
                report.retries += 1
                await sleep(error.retry_after)
                if attempt == max_attempts:
                    report.failed += 1
                continue
            except TelegramForbiddenError, TelegramBadRequest:
                report.unreachable += 1
            except TelegramNetworkError, TelegramAPIError:
                report.failed += 1
            break
        await sleep(interval)
    return report
