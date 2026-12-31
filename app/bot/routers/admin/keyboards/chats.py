from app.bot.i18n.core import I18nContext
from app.bot.routers.admin.callback import (
    AddChat,
    AdminMenu,
    ChatPage,
    MassForwardStart,
    NotificationPause,
    RemoveChat,
    SelectChat,
)
from app.domain.chat.chat import Chat

from aiogram.types import (
    InlineKeyboardMarkup,
    KeyboardButton,
    KeyboardButtonRequestChat,
    ReplyKeyboardMarkup,
    WebAppInfo,
)
from aiogram.utils.keyboard import InlineKeyboardBuilder

WEB_ADMIN_URL = "https://app.21id.uz/admin"


def get(i18n: I18nContext) -> InlineKeyboardMarkup:
    """Show the private admin menu."""
    builder = InlineKeyboardBuilder()
    builder.button(text=i18n.get("btn-admin-chat-add"), callback_data=AddChat())
    builder.button(text=i18n.get("btn-admin-chat-list"), callback_data=ChatPage())
    builder.button(
        text=i18n.get("btn-admin-notification-pause"), callback_data=NotificationPause()
    )
    builder.button(
        text=i18n.get("btn-admin-mass-forward"), callback_data=MassForwardStart()
    )
    for page in ("messages", "students"):
        builder.button(
            text=i18n.get(f"btn-admin-web-{page}"),
            web_app=WebAppInfo(url=f"{WEB_ADMIN_URL}/{page}"),
        )
    builder.adjust(1)
    return builder.as_markup()


def get_picker(i18n: I18nContext, request_id: int) -> ReplyKeyboardMarkup:
    """Let Telegram offer groups that already include the bot."""
    button = KeyboardButton(
        text=i18n.get("btn-admin-chat-select"),
        request_chat=KeyboardButtonRequestChat(
            request_id=request_id, chat_is_channel=False, bot_is_member=True
        ),
    )
    return ReplyKeyboardMarkup(
        keyboard=[[button]], resize_keyboard=True, one_time_keyboard=True
    )


def get_list(
    i18n: I18nContext, chats: list[Chat], page: int, has_next: bool
) -> InlineKeyboardMarkup:
    """List the current page of groups with removal and navigation buttons."""
    builder = InlineKeyboardBuilder()
    for chat in chats:
        title = f"{chat.title} ({chat.chat_id})" if chat.title else str(chat.chat_id)
        builder.button(
            text=title, callback_data=SelectChat(chat_id=chat.chat_id, page=page)
        )

    if page > 0:
        builder.button(
            text=i18n.get("btn-admin-chat-previous"),
            callback_data=ChatPage(page=page - 1),
        )
    if has_next:
        builder.button(
            text=i18n.get("btn-admin-chat-next"), callback_data=ChatPage(page=page + 1)
        )
    builder.button(text=i18n.get("btn-back"), callback_data=AdminMenu())
    builder.adjust(1)
    return builder.as_markup()


def get_confirmation(i18n: I18nContext, chat: Chat, page: int) -> InlineKeyboardMarkup:
    """Ask for confirmation before removing a particular chat record."""
    builder = InlineKeyboardBuilder()
    builder.button(
        text=i18n.get("btn-admin-chat-remove"),
        callback_data=RemoveChat(chat_id=chat.chat_id, record_id=str(chat.id)),
    )
    builder.button(text=i18n.get("btn-back"), callback_data=ChatPage(page=page))
    builder.adjust(1)
    return builder.as_markup()
