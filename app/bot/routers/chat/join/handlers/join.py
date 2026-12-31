from datetime import datetime

import sentry_sdk

from app.bootstrap import Container
from app.bot.routers.chat.community import captcha
from app.bot.routers.chat.community.identity import render_id_post
from app.bot.routers.chat.community.router import sync_telegram_managers
from app.bot.routers.chat.join.router import router
from app.bot.routers.chat.join.welcome import welcome_dm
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
async def handle_join(event: ChatMemberUpdated, container: Container, bot: Bot) -> None:
    """Record a student joining or apply the configured policy to a new bot."""
    member = event.new_chat_member.user
    await _captcha_newcomer(container, bot, event)
    await _record_member(container, bot, event.chat.id, member, event.date, joined=True)
    if event.new_chat_member.status in (
        ChatMemberStatus.CREATOR,
        ChatMemberStatus.ADMINISTRATOR,
    ):
        await sync_telegram_managers(container, bot, event.chat.id)


async def _captcha_newcomer(
    container: Container, bot: Bot, event: ChatMemberUpdated
) -> None:
    """Challenge who joined by themselves or whom the bot had to let in unasked."""
    member = event.new_chat_member.user
    # RESTRICTED members carry an earlier mute that solving must not lift
    if (
        member.is_bot
        or event.new_chat_member.status != ChatMemberStatus.MEMBER
        or event.from_user.id not in (member.id, bot.id)
    ):
        return
    chat = await container.chat_service.get_by_telegram_id(event.chat.id)
    if not chat or not chat.is_configured or not chat.moderation.captcha:
        return
    user = await container.user_service.get_by_telegram_id(member.id)
    language = (user and user.language) or member.language_code or "en"
    i18n = container.i18n_core.get_context(language)
    await captcha.challenge_member(container, bot, chat, member.id, i18n)


@router.chat_member(ChatMemberUpdatedFilter(member_status_changed=LEAVE_TRANSITION))
async def handle_leave(
    event: ChatMemberUpdated, container: Container, bot: Bot
) -> None:
    """Record a student leaving and revoke any Telegram-derived grant."""
    await _record_member(
        container,
        bot,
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
async def service_join(message: Message, container: Container, bot: Bot) -> None:
    """Track service-message joins when member updates are unavailable."""
    for member in message.new_chat_members or []:
        await _record_member(
            container, bot, message.chat.id, member, message.date, joined=True
        )


@router.message(F.left_chat_member)
async def service_leave(message: Message, container: Container, bot: Bot) -> None:
    """Track service-message departures when member updates are unavailable."""
    if message.left_chat_member:
        await _record_member(
            container,
            bot,
            message.chat.id,
            message.left_chat_member,
            message.date,
            joined=False,
        )


async def _record_member(
    container: Container,
    bot: Bot,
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
        if joined:
            await _remove_bot(container, bot, chat, member.id)
        return

    user = await container.user_service.get_by_telegram_id(member.id)
    if not user or not user.is_verified:
        return

    await container.user_service.update_telegram_username(user, member.username)
    if joined:
        user = await container.student_sync.refresh(user)
    changed = await container.communities.update_membership(
        chat.community_id, user.id, member.id, joined, at
    )
    if not changed:
        return
    if joined:
        await _admit(container, bot, chat, user, member.id)
    else:
        await container.user_service.remove_community(user.id, chat.community_id)


async def _admit(
    container: Container, bot: Bot, chat: Chat, user: User, telegram_id: int
) -> None:
    """Record a new member and greet them once."""
    await container.chat_service.add_member(chat, user.id)
    if chat.is_configured and await container.redis.set(
        f"rl:community-welcome:{chat.chat_id}:{telegram_id}", 1, nx=True, ex=60
    ):
        await _welcome_student(container, bot, chat, user, telegram_id)


async def _remove_bot(
    container: Container, bot: Bot, chat: Chat, telegram_id: int
) -> None:
    """Ban a bot that joined a group with the anti-bot filter on."""
    if telegram_id == bot.id or not (chat.is_configured and chat.moderation.anti_bots):
        return
    chat_id = chat.chat_id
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
) -> None:
    if chat.id_topic_id and chat.community_id:
        try:
            owner_i18n = container.i18n_core.get_context(user.language or "en")
            text, keyboard = await render_id_post(container, bot, user, owner_i18n)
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

    await welcome_dm(container, bot, chat, user, user_tg_id)
