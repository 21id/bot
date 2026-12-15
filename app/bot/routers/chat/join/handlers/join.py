from datetime import datetime

import sentry_sdk

from app.bootstrap import Container
from app.bot.i18n.core import I18nContext
from app.bot.routers.chat.community.identity import render_id_post
from app.bot.routers.chat.community.router import sync_telegram_managers
from app.bot.routers.chat.join.router import router
from app.domain.chat.chat import Chat
from app.domain.user.user import User

from aiogram import Bot, F
from aiogram.enums import ChatMemberStatus, ParseMode
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import ChatMemberUpdatedFilter, JOIN_TRANSITION, LEAVE_TRANSITION
from aiogram.types import ChatMemberUpdated, Message, User as TelegramUser


@router.my_chat_member()
async def register_chat(
    event: ChatMemberUpdated, container: Container, bot: Bot
) -> None:
    """Discover groups and update availability and Telegram administrator access."""
    active = event.new_chat_member.status in (
        ChatMemberStatus.MEMBER,
        ChatMemberStatus.ADMINISTRATOR,
        ChatMemberStatus.CREATOR,
    )
    if active:
        await container.chat_service.register(
            event.chat.id, event.chat.title, configured=False
        )
    await container.communities.set_bot_status(event.chat.id, active)
    if event.new_chat_member.status == ChatMemberStatus.ADMINISTRATOR:
        await sync_telegram_managers(container, bot, event.chat.id)
    elif active:
        await container.communities.sync_managers(event.chat.id, [])


@router.chat_member(ChatMemberUpdatedFilter(member_status_changed=JOIN_TRANSITION))
async def handle_join(
    event: ChatMemberUpdated, container: Container, i18n: I18nContext, bot: Bot
) -> None:
    """Record a student joining or apply the configured policy to a new bot."""
    member = event.new_chat_member.user
    await _record_member(
        container, bot, i18n, event.chat.id, member, event.date, joined=True
    )
    if event.new_chat_member.status in (
        ChatMemberStatus.CREATOR,
        ChatMemberStatus.ADMINISTRATOR,
    ):
        await sync_telegram_managers(container, bot, event.chat.id)


@router.chat_member(ChatMemberUpdatedFilter(member_status_changed=LEAVE_TRANSITION))
async def handle_leave(
    event: ChatMemberUpdated, container: Container, i18n: I18nContext, bot: Bot
) -> None:
    """Record a student leaving and revoke any Telegram-derived grant."""
    await _record_member(
        container,
        bot,
        i18n,
        event.chat.id,
        event.new_chat_member.user,
        event.date,
        joined=False,
    )
    if event.old_chat_member.status in (
        ChatMemberStatus.CREATOR,
        ChatMemberStatus.ADMINISTRATOR,
    ):
        await sync_telegram_managers(container, bot, event.chat.id)


@router.chat_member()
async def member_role_changed(
    event: ChatMemberUpdated, container: Container, bot: Bot
) -> None:
    """Reconcile Telegram-derived access when an administrator's role changes."""
    roles = {ChatMemberStatus.CREATOR, ChatMemberStatus.ADMINISTRATOR}
    if event.old_chat_member.status in roles or event.new_chat_member.status in roles:
        await sync_telegram_managers(container, bot, event.chat.id)


@router.message(F.new_chat_members)
async def service_join(
    message: Message, container: Container, i18n: I18nContext, bot: Bot
) -> None:
    """Track service-message joins when member updates are unavailable."""
    for member in message.new_chat_members or []:
        await _record_member(
            container, bot, i18n, message.chat.id, member, message.date, joined=True
        )


@router.message(F.left_chat_member)
async def service_leave(
    message: Message, container: Container, i18n: I18nContext, bot: Bot
) -> None:
    """Track service-message departures when member updates are unavailable."""
    if message.left_chat_member:
        await _record_member(
            container,
            bot,
            i18n,
            message.chat.id,
            message.left_chat_member,
            message.date,
            joined=False,
        )


async def _record_member(
    container: Container,
    bot: Bot,
    i18n: I18nContext,
    chat_id: int,
    member: TelegramUser,
    at: datetime,
    *,
    joined: bool,
) -> None:
    chat = await container.chat_service.get_by_telegram_id(chat_id)
    if not chat or not chat.community_id:
        return
    if member.is_bot:
        if (
            joined
            and member.id != bot.id
            and chat.is_configured
            and chat.moderation.anti_bots
        ):
            await _remove_bot(container, bot, chat_id, member.id)
        return

    user = await container.user_service.get_by_telegram_id(member.id)
    if not user or not user.is_verified:
        return

    await container.user_service.update_telegram_username(user, member.username)
    changed = await container.communities.update_membership(
        chat.community_id, user.id, member.id, joined, at
    )
    if not changed:
        return
    if joined:
        await container.chat_service.add_member(chat, user.id)
        if chat.is_configured and await container.redis.set(
            f"rl:community-welcome:{chat_id}:{member.id}", 1, nx=True, ex=60
        ):
            await _welcome_student(container, bot, chat, user, member.id, i18n)
    else:
        await container.user_service.remove_community(user.id, chat.community_id)


async def _remove_bot(
    container: Container, bot: Bot, chat_id: int, telegram_id: int
) -> None:
    if not await container.redis.set(
        f"rl:community-bot:{chat_id}:{telegram_id}", 1, nx=True, ex=60
    ):
        return
    try:
        member = await bot.get_chat_member(chat_id, telegram_id)
        if member.status in (ChatMemberStatus.MEMBER, ChatMemberStatus.RESTRICTED):
            await bot.ban_chat_member(chat_id, telegram_id)
    except TelegramAPIError:
        sentry_sdk.add_breadcrumb(
            message="community anti-bot action failed", level="warning"
        )


async def _welcome_student(
    container: Container,
    bot: Bot,
    chat: Chat,
    user: User,
    user_tg_id: int,
    i18n: I18nContext,
) -> None:
    if chat.id_topic_id and chat.community_id:
        try:
            text, keyboard = await render_id_post(bot, user)
            post = await bot.send_message(
                chat_id=chat.chat_id,
                message_thread_id=chat.id_topic_id,
                text=text,
                reply_markup=keyboard,
                parse_mode=ParseMode.HTML,
            )
            await container.communities.store_id_post(
                chat.community_id, user.id, chat.chat_id, post.message_id
            )
        except TelegramAPIError:
            sentry_sdk.add_breadcrumb(
                message="community ID post failed", level="warning"
            )

    try:
        text = i18n.get(
            "chat-join-welcome", nickname=user.nickname, chat_title=chat.title
        )
        if chat.desc_on_join:
            text += i18n.get("chat-join-message", text=chat.desc_on_join)
        await bot.send_message(chat_id=user_tg_id, text=text)
    except TelegramAPIError:
        # User hasn't started the bot or blocked it.
        pass
