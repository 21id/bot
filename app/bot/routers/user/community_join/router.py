"""Private-chat side of community joining: private links and the captcha."""

from app.bootstrap import Container
from app.bot.i18n.core import I18nContext
from app.bot.routers.chat.community import captcha
from app.bot.routers.chat.community.join_links import allows_link, link_state
from app.bot.routers.user.registration.keyboards import welcome as welcome_kb
from app.domain.user.user import User

from aiogram import Bot, F, Router
from aiogram.filters import CommandObject, CommandStart
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)

router = Router(name="community_join")
router.message.filter(F.chat.type == "private")


@router.message(
    CommandStart(deep_link=True, magic=F.args.regexp(r"^j_[A-Za-z0-9_-]{8,32}$"))
)
async def private_link(
    message: Message,
    command: CommandObject,
    bot: Bot,
    container: Container,
    i18n: I18nContext,
    db_user: User | None,
) -> None:
    """Show the Telegram invite only to a student the link's filter admits."""
    if not message.from_user or not command.args:
        return
    if not await container.redis.set(
        f"rl:community-link:{message.from_user.id}", 1, nx=True, ex=2
    ):
        return
    policy = await container.mongo.db["web_community_join_links"].find_one(
        {"code": command.args.removeprefix("j_")}
    )
    chat = (
        await container.chat_service.get_by_community_id(policy["community_id"])
        if policy
        else None
    )
    user_id = str(db_user.id) if db_user else None
    if (
        not policy
        or link_state(policy, user_id)
        or not chat
        or not chat.is_configured
        or not chat.telegram_active
    ):
        await message.answer(i18n.get("link-invalid"))
        return
    if not db_user or not db_user.is_verified:
        await message.answer(
            i18n.get("link-verify-first"), reply_markup=welcome_kb.get(i18n)
        )
        return
    user = await container.student_sync.refresh(db_user)
    if not await allows_link(container, chat, user, policy["invite_link"]):
        await message.answer(i18n.get("link-denied", chat_title=chat.title))
        return
    keyboard = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text=i18n.get("btn-join-chat"), url=policy["invite_link"]
                )
            ]
        ]
    )
    await message.answer(
        i18n.get("link-ready", chat_title=chat.title),
        reply_markup=keyboard,
        protect_content=True,
    )


@router.message(CommandStart(deep_link=True, magic=F.args.regexp(r"^cap_-?\d+$")))
async def captcha_start(
    message: Message,
    command: CommandObject,
    bot: Bot,
    container: Container,
    i18n: I18nContext,
) -> None:
    """Send the waiting question to a muted member who opened the bot."""
    if not message.from_user or not command.args:
        return
    chat_id = int(command.args.removeprefix("cap_"))
    if not await captcha.resend(container, bot, chat_id, message.from_user.id, i18n):
        await message.answer(i18n.get("captcha-expired"))


@router.callback_query(F.data.startswith(captcha.CALLBACK))
async def captcha_answer(
    callback: CallbackQuery, bot: Bot, container: Container, i18n: I18nContext
) -> None:
    """Judge a captcha button."""
    key = await captcha.answer(
        container, bot, callback.from_user.id, callback.data or "", i18n
    )
    await callback.answer(i18n.get(key, chat_title=""), show_alert=True)
