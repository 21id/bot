import html

import sentry_sdk

from app.bootstrap import Container
from app.bot.routers.chat.join.router import router
from app.bot.routers.user.registration.keyboards import (
    student_deeplink as student_deeplink_kb,
)
from app.bot.i18n.core import I18nContext
from app.domain.chat.chat import Chat
from app.domain.user.user import User

from aiogram import F, Bot
from aiogram.enums import ParseMode
from aiogram.exceptions import TelegramAPIError
from aiogram.types import ChatMemberUpdated, Message, User as TelegramUser
from aiogram.filters import ChatMemberUpdatedFilter, JOIN_TRANSITION, LEAVE_TRANSITION


@router.my_chat_member(ChatMemberUpdatedFilter(member_status_changed=JOIN_TRANSITION))
async def register_chat(event: ChatMemberUpdated, container: Container) -> None:
    """Record a group when the bot joins it."""
    await container.chat_service.register(
        event.chat.id, event.chat.title, configured=False
    )


@router.chat_member(ChatMemberUpdatedFilter(member_status_changed=JOIN_TRANSITION))
async def handle_join(
    event: ChatMemberUpdated, container: Container, i18n: I18nContext, bot: Bot
) -> None:
    """Handling chat joins."""
    membership = await _update_membership(
        container, event.chat.id, event.new_chat_member.user, joined=True
    )
    if membership:
        chat, user = membership
        if chat.is_configured:
            await _welcome_student(
                bot, chat, user, event.new_chat_member.user.id, event.chat.title, i18n
            )


@router.chat_member(ChatMemberUpdatedFilter(member_status_changed=LEAVE_TRANSITION))
async def handle_leave(event: ChatMemberUpdated, container: Container) -> None:
    """Remove a departing student from the chat's membership."""
    await _update_membership(
        container, event.chat.id, event.new_chat_member.user, joined=False
    )


@router.message(F.new_chat_members)
async def service_join(message: Message, container: Container) -> None:
    """Track service-message joins when the bot lacks admin permissions."""
    for member in message.new_chat_members or []:
        await _update_membership(container, message.chat.id, member, joined=True)


@router.message(F.left_chat_member)
async def service_leave(message: Message, container: Container) -> None:
    """Track service-message departures when the bot lacks admin permissions."""
    if message.left_chat_member:
        await _update_membership(
            container, message.chat.id, message.left_chat_member, joined=False
        )


async def _update_membership(
    container: Container, chat_id: int, member: TelegramUser, *, joined: bool
) -> tuple[Chat, User] | None:
    if member.is_bot:
        return None

    chat = await container.chat_service.get_by_telegram_id(chat_id)
    if not chat or chat.community_id is None:
        return None

    user = await container.user_service.get_by_telegram_id(member.id)
    if not user or not user.is_verified:
        return None

    if joined:
        await container.chat_service.add_member(chat, user.id)
    else:
        await container.user_service.remove_community(user.id, chat.community_id)
    return chat, user


async def _welcome_student(
    bot: Bot,
    chat: Chat,
    user: User,
    user_tg_id: int,
    chat_title: str | None,
    i18n: I18nContext,
) -> None:
    # If there is ID topic set - try to send message there
    if chat.id_topic_id:
        # Try to send message to ID topic
        try:
            campus = user.campus.short_name if user.campus else "-"
            local_text = (
                f'<a href="tg://user?id={user_tg_id}">'
                f"{html.escape(user.nickname)}</a> "
                f"({html.escape(str(user.wave_name))}, {html.escape(campus)})"
            )

            chat_info = await bot.get_chat(user_tg_id)
            if not chat_info.has_private_forwards:
                keyboard = student_deeplink_kb.get(
                    chat_id=user_tg_id, nickname=user.nickname
                )
            else:
                keyboard = student_deeplink_kb.get(nickname=user.nickname)

            await bot.send_message(
                chat_id=chat.chat_id,
                message_thread_id=chat.id_topic_id,
                text=local_text,
                reply_markup=keyboard,
                parse_mode=ParseMode.HTML,
            )
        except TelegramAPIError as e:
            sentry_sdk.capture_exception(e)

    # Try to send welcome message to user
    try:
        text = i18n.get(
            "chat-join-welcome",
            nickname=user.nickname,
            chat_title=chat.title or chat_title,
        )

        # Adding chat description
        if chat.desc_on_join:
            text += i18n.get("chat-join-message", text=chat.desc_on_join)

        await bot.send_message(
            chat_id=user_tg_id,
            text=text,
        )
    except TelegramAPIError:
        # User hasn't started the bot or blocked it - nothing to do
        pass
