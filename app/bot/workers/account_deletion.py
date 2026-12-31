"""The Telegram side of an account deletion queued in `account_deletions` by web-app."""

import asyncio
from datetime import UTC, datetime, timedelta

import sentry_sdk

from aiogram import Bot
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError
from app.bootstrap import Container

from pymongo import ReturnDocument

LEASE = timedelta(minutes=5)

REMOVED = {
    "en": "This ID card was removed.",
    "ru": "Это удостоверение удалено.",
    "uz": "Bu ID karta o‘chirildi.",
    "uz_new": "Bu ID karta öçirildi.",
    "tg": "Ин корти ID нест карда шуд.",
}
FAREWELL = {
    "en": (
        "Your 21ID account was deleted. Your School 21 record stays. Send "
        "/start to register again."
    ),
    "ru": (
        "Ваш аккаунт 21ID удалён. Запись School 21 остаётся. Чтобы "
        "зарегистрироваться снова, отправьте /start."
    ),
    "uz": (
        "21ID akkauntingiz o‘chirildi. School 21 yozuvingiz saqlanadi. Qayta "
        "ro‘yxatdan o‘tish uchun /start yuboring."
    ),
    "uz_new": (
        "21ID akkauntiñiz öçirildi. School 21 yozuviñiz saqlanadi. Qayta "
        "röyxatdan ötiş uçun /start yuboriñ."
    ),
    "tg": (
        "Ҳисоби 21ID-и шумо нест шуд. Сабти School 21 боқӣ мемонад. Барои аз "
        "нав сабти ном кардан /start фиристед."
    ),
}


async def remove_post(bot: Bot, chat_id: int, message_id: int, text: str) -> None:
    """Delete a posted ID card; where Telegram refuses, overwrite its contents."""
    try:
        await bot.delete_message(chat_id, message_id)
        return
    except TelegramForbiddenError:
        return  # The bot is no longer in the chat.
    except TelegramBadRequest:
        pass  # Already gone, or too old to delete.
    try:
        await bot.edit_message_text(
            text, chat_id=chat_id, message_id=message_id, reply_markup=None
        )
    except TelegramBadRequest, TelegramForbiddenError:
        pass


async def process_next(container: Container, bot: Bot) -> bool:
    """Claim and finish one deletion; False when none waits.

    A network or flood error leaves the job claimed: it is retried after the lease.
    """
    jobs = container.mongo.db["account_deletions"]
    now = datetime.now(UTC)
    job = await jobs.find_one_and_update(
        {
            "status": "running",
            "bot": "waiting",
            "$or": [
                {"bot_claimed_at": {"$exists": False}},
                {"bot_claimed_at": {"$lt": now - LEASE}},
            ],
        },
        {"$set": {"bot_claimed_at": now}},
        sort=[("requested_at", 1)],
        return_document=ReturnDocument.AFTER,
    )
    if job is None:
        return False

    language = job.get("language") or "en"
    for post in job.get("posts", []):
        await remove_post(
            bot,
            post["chat_id"],
            post["message_id"],
            REMOVED.get(language, REMOVED["en"]),
        )
    if telegram_id := job.get("telegram_id"):
        try:
            await bot.send_message(telegram_id, FAREWELL.get(language, FAREWELL["en"]))
        except TelegramBadRequest, TelegramForbiddenError:
            pass  # The student blocked or never opened the bot.
    await jobs.update_one(
        {"_id": job["_id"]},
        {"$set": {"bot": "done", "next_attempt_at": datetime.now(UTC)}},
    )
    return True


async def run(container: Container, bot: Bot) -> None:
    """Finish deletions until cancelled."""
    while True:
        try:
            if await process_next(container, bot):
                await asyncio.sleep(1)
                continue
        except Exception as e:
            sentry_sdk.capture_exception(e)
        await asyncio.sleep(5)
