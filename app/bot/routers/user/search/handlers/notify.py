import re

from app.bootstrap import Container
from app.bot.i18n.core import I18nContext
from app.bot.routers.user.search.callback import AskStudent, SendNotification
from app.bot.routers.user.search.card import student_card
from app.bot.routers.user.search.delivery import RESULT_KEYS, ask
from app.bot.routers.user.search.router import router
from app.domain.user.user import User

from aiogram import Bot
from aiogram.enums import ChatType
from aiogram.exceptions import TelegramAPIError
from aiogram.types import CallbackQuery, Message


async def _participants(
    callback: CallbackQuery, nickname: str, container: Container, i18n: I18nContext
) -> tuple[User, User] | None:
    """Return the verified sender and recipient, or explain what is missing."""
    sender = await container.user_service.get_by_telegram_id(callback.from_user.id)
    if not sender or not sender.is_verified:
        await callback.answer(i18n.get("notify-not-registered"), show_alert=True)
        return None
    nickname = nickname.lower()
    recipient = (
        await container.user_service.get_by_nickname(nickname)
        if re.fullmatch(r"[a-z]{1,8}", nickname)
        else None
    )
    if not recipient or not recipient.is_verified:
        await callback.answer(i18n.get("peer-result-not-found"), show_alert=True)
        return None
    return sender, recipient


async def _community_id(callback: CallbackQuery, container: Container) -> str | None:
    """Return the community of the group the button was pressed in."""
    message = callback.message
    if not isinstance(message, Message) or message.chat.type == ChatType.PRIVATE:
        return None
    chat = await container.chat_service.get_by_telegram_id(message.chat.id)
    return chat.community_id if chat else None


def _result(result: tuple[str, int], recipient: User, i18n: I18nContext) -> str:
    outcome, seconds = result
    return i18n.get(RESULT_KEYS[outcome], nickname=recipient.nickname, seconds=seconds)


@router.callback_query(AskStudent.filter())
async def ask_student(
    callback: CallbackQuery,
    callback_data: AskStudent,
    container: Container,
    bot: Bot,
    i18n: I18nContext,
) -> None:
    """Notify the found student or ask for their contact."""
    pair = await _participants(callback, callback_data.nickname, container, i18n)
    if not pair:
        return
    sender, recipient = pair
    result = await ask(
        container,
        bot,
        callback_data.kind,
        sender,
        recipient,
        await _community_id(callback, container),
        callback.id,
    )
    if result is None:
        await callback.answer()
        return
    await callback.answer(_result(result, recipient, i18n), show_alert=True)


@router.callback_query(SendNotification.filter())
async def notify_user(
    callback: CallbackQuery,
    callback_data: SendNotification,
    container: Container,
    bot: Bot,
    i18n: I18nContext,
) -> None:
    """Handle an old button: notify, and show the finder who they looked for."""
    pair = await _participants(callback, callback_data.nickname, container, i18n)
    if not pair:
        return
    sender, recipient = pair
    result = await ask(
        container,
        bot,
        "notify",
        sender,
        recipient,
        await _community_id(callback, container),
        callback.id,
    )
    if result is None:
        await callback.answer()
        return
    await callback.answer(_result(result, recipient, i18n), show_alert=True)

    if recipient.id == sender.id:
        return
    visibility = await container.notification_service.visibility(
        str(sender.id), recipient
    )
    # Old buttons predate the search delay, so they prove no permission
    if not visibility.searchable:
        return
    text, keyboard = await student_card(
        container, bot, recipient, i18n, viewer_id=str(sender.id), private=True
    )
    try:
        await bot.send_message(callback.from_user.id, text, reply_markup=keyboard)
    except TelegramAPIError:
        # The finder never opened the bot; the alert above already answered
        pass
