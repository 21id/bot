"""Messages between students and the administrator."""

from app.bootstrap import Container
from app.bot.i18n.core import I18nContext
from app.domain.community.suggestions import Suggestions

from aiogram import Bot
from aiogram.exceptions import (
    TelegramAPIError,
    TelegramBadRequest,
    TelegramForbiddenError,
)


async def admin_i18n(container: Container) -> I18nContext:
    """Administrator's language, whoever triggered the message."""
    admin = await container.user_service.get_by_telegram_id(container.admin_id)
    return container.i18n_core.get_context((admin and admin.language) or "en")


async def send(container: Container, bot: Bot, telegram_id: int, text: str) -> str:
    """Send to a student: "sent", "blocked" (cannot receive) or "failed"."""
    try:
        await bot.send_message(telegram_id, text)
    except TelegramForbiddenError:
        await container.notification_service.repo.set_bot_blocked(telegram_id, True)
        return "blocked"
    except TelegramBadRequest:
        return "blocked"
    except TelegramAPIError:
        return "failed"
    return "sent"


async def send_result(
    container: Container, bot: Bot, suggestion_id: str | None = None
) -> str | None:
    """Tell one author the review result; None when nothing waits."""
    suggestions = Suggestions(container.mongo.db)
    row = await suggestions.claim_result(suggestion_id)
    if row is None:
        return None
    user = await container.user_service.get_by_id(str(row["user_id"]))
    if not user or not user.telegram_id:
        return "blocked"
    i18n = container.i18n_core.get_context(user.language or "en")
    text = i18n.get(
        f"suggest-{row['status']}",
        title=row["title"],
        reason=row.get("reason") or "—",
    )
    outcome = await send(container, bot, user.telegram_id, text)
    if outcome == "failed":
        await suggestions.release_result(row["_id"])
    return outcome
