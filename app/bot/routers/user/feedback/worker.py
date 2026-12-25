"""Tells authors about suggestions reviewed on the web."""

import asyncio

from app.bootstrap import Container
from app.bot.routers.user.feedback.delivery import send_result
from app.bot.routers.user.feedback.router import router

import sentry_sdk
from aiogram import Bot

INTERVAL = 30
_tasks: set[asyncio.Task[None]] = set()


async def drain(container: Container, bot: Bot) -> None:
    """Deliver every waiting result, stopping on a temporary failure."""
    while await send_result(container, bot) not in (None, "failed"):
        await asyncio.sleep(0.1)


async def run(container: Container, bot: Bot) -> None:
    """Poll for reviewed suggestions until cancelled."""
    while True:
        try:
            await drain(container, bot)
        except Exception as e:
            sentry_sdk.capture_exception(e)
        await asyncio.sleep(INTERVAL)


@router.startup()
async def start(container: Container, bot: Bot) -> None:
    """Start polling with the bot."""
    _tasks.add(asyncio.create_task(run(container, bot)))


@router.shutdown()
async def stop() -> None:
    """Stop polling with the bot."""
    for task in _tasks:
        task.cancel()
    await asyncio.gather(*_tasks, return_exceptions=True)
    _tasks.clear()
