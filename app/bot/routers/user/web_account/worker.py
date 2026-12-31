import asyncio

from app.bootstrap import Container
from app.bot.workers import broadcasts
from app.bot.routers.user.web_account.delivery import deliver_next
from app.bot.routers.user.web_signin.report import report_undone
from app.bot.routers.user.search.delivery import deliver_pending
from app.bot.routers.user.web_account.keyboard import test_invite as test_invite_kb

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError
import sentry_sdk


async def run(container: Container, bot: Bot) -> None:
    """Process pending student web outboxes until polling stops."""
    while True:
        results = await asyncio.gather(
            _onboard_next(container),
            _notify_next(container, bot),
            deliver_next(container, bot),
            deliver_pending(container, bot),
            report_undone(container, bot),
            return_exceptions=True,
        )
        for result in results:
            if isinstance(result, Exception):
                sentry_sdk.capture_message(
                    f"Student web outbox processing failed ({type(result).__name__})"
                )
        await asyncio.sleep(2)


async def _onboard_next(container: Container) -> None:
    subject = await container.web_accounts.onboard_next()
    if subject:
        await broadcasts.enqueue_welcome(container, {"_id": subject})


async def _notify_next(container: Container, bot: Bot) -> None:
    invite = await container.web_accounts.claim_test_invite()
    if not invite:
        return
    student = await container.user_service.get_by_id(str(invite["subject"]))
    if not student or not student.is_verified or student.telegram_id is None:
        return
    if not await container.redis.set(
        f"rl:web-test-invite:{student.id}", 1, nx=True, ex=60
    ):
        return

    i18n = container.i18n_core.get_context(student.language or "en")
    name = " ".join(invite["name"].split())
    try:
        await bot.send_message(
            student.telegram_id,
            text=i18n.get("web-test-invite-text", app_name=name),
            reply_markup=test_invite_kb.get(i18n, invite["_id"]),
        )
    except TelegramAPIError:
        sentry_sdk.capture_message("Telegram could not deliver a student test invite")
        return
    await container.web_accounts.mark_invite_notified(invite["_id"])
