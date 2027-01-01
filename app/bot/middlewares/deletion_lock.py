"""A locked account may only sign in to the portal, to cancel."""

from collections.abc import Awaitable, Callable
from typing import Any

from aiogram.types import TelegramObject, Update
from app.bootstrap import Container

LOCKED = {
    "en": "Your account is scheduled for deletion. Sign in to 21ID to cancel it.",
    "ru": "Ваш аккаунт ждёт удаления. Войдите в 21ID, чтобы отменить его.",
    "uz": "Akkauntingiz o‘chirilishi kutilmoqda. Bekor qilish uchun 21ID’ga kiring.",
    "uz_new": "Akkauntiñiz öçirilişi kutilmoqda. Bekor qiliş uçun 21ID’ga kiriñ.",
    "tg": (
        "Ҳисоби шумо дар навбати несткунӣ аст. Барои бекор кардан ба 21ID "
        "ворид шавед."
    ),
}


async def lock_deleting_accounts(
    handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
    event: TelegramObject,
    data: dict[str, Any],
) -> Any:  # noqa: ANN401
    """Stop private messages, buttons and inline queries of locked accounts."""
    if not isinstance(event, Update):
        return await handler(event, data)
    message, query = event.message, event.callback_query
    inline = event.inline_query
    sender = (
        message.from_user
        if message and message.chat.type == "private"
        else query.from_user if query else inline.from_user if inline else None
    )
    # Signing in to the portal is how a deletion is cancelled.
    if (
        not sender
        or (message and (message.text or "").startswith("/start si_"))
        or (query and (query.data or "").startswith(("wsi:", "wsn:")))
    ):
        return await handler(event, data)
    container: Container = data["container"]
    user = await container.mongo.db["user"].find_one(
        {"telegram_id": sender.id, "deletion_locked_at": {"$ne": None}},
        {"language": 1},
    )
    if not user:
        return await handler(event, data)
    text = LOCKED.get(user.get("language") or "en", LOCKED["en"])
    if message:
        await message.answer(text)
    elif query:
        await query.answer(text, show_alert=True)
    return None
