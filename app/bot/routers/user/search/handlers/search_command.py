from app.bootstrap import Container
from app.bot.routers.chat.community.identity import render_id_post
from app.bot.routers.user.search.router import router
from app.bot.filters.user_verified import UserVerified
from app.bot.routers.user.search.card import student_card
from app.bot.i18n.core import I18nContext
from app.domain.user.user import User

from aiogram import Bot, F
from aiogram.exceptions import TelegramAPIError
from aiogram.fsm.context import FSMContext
from aiogram.types import (
    KeyboardButton,
    KeyboardButtonRequestUsers,
    Message,
    ReplyKeyboardMarkup,
    ReplyKeyboardRemove,
)
from aiogram.filters import Command, CommandObject
from aiogram.enums import ChatType, ParseMode

# Tells this picker's answer apart from the account migration one
PICK_REQUEST_ID = 2


async def _resolve(message: Message, args: str, container: Container) -> User | None:
    """Find a student by Telegram ID, nickname, username or replied message."""
    users = container.user_service
    if args.isdecimal() and len(args) < 19:
        return await users.get_by_telegram_id(int(args))
    if args and not args.startswith("@"):
        if user := await users.get_by_nickname(args.lower()):
            return user
    if args:
        # A username is often typed without the @
        username = args.removeprefix("@")
        user_id = await container.notification_service.find_by_username(username)
        return await users.get_by_id(user_id) if user_id else None
    reply = message.reply_to_message
    if reply and reply.from_user:
        return await users.get_by_telegram_id(reply.from_user.id)
    return None


def _contact_picker(i18n: I18nContext) -> ReplyKeyboardMarkup:
    request = KeyboardButtonRequestUsers(
        request_id=PICK_REQUEST_ID, user_is_bot=False, max_quantity=1
    )
    button = KeyboardButton(text=i18n.get("btn-choose-contact"), request_users=request)
    return ReplyKeyboardMarkup(
        keyboard=[[button]], resize_keyboard=True, one_time_keyboard=True
    )


@router.message(Command(commands=["find", "search"]), UserVerified(verified=True))
async def search(
    message: Message,
    command: CommandObject,
    container: Container,
    bot: Bot,
    i18n: I18nContext,
    db_user: User,
    state: FSMContext,
) -> None:
    """Find one student and offer what can be done about them."""
    args = (command.args or "").strip()
    if not args and not message.reply_to_message:
        # Telegram offers the contact picker in private chats only
        if message.chat.type != ChatType.PRIVATE:
            await message.reply(i18n.get("search-usage"))
            return
        prompt = await message.answer(
            i18n.get("search-choose"), reply_markup=_contact_picker(i18n)
        )
        await state.update_data(search_prompt_id=prompt.message_id)
        return

    user = await _resolve(message, args, container)
    viewer_id = str(db_user.id)
    if not user or not user.is_verified:
        await message.reply(i18n.get("search-not-found"))
        return

    text, keyboard = await student_card(
        container,
        bot,
        user,
        i18n,
        viewer_id=viewer_id,
        private=message.chat.type == ChatType.PRIVATE,
    )
    await message.answer(text=text, reply_markup=keyboard)


@router.message(
    F.users_shared.request_id == PICK_REQUEST_ID,
    F.chat.type == ChatType.PRIVATE,
    UserVerified(verified=True),
)
async def contact_chosen(
    message: Message,
    container: Container,
    bot: Bot,
    i18n: I18nContext,
    db_user: User,
    state: FSMContext,
) -> None:
    """Show the card of the student behind the chosen contact."""
    if prompt_id := await state.get_value("search_prompt_id"):
        await state.update_data(search_prompt_id=None)
        try:
            await bot.delete_message(message.chat.id, prompt_id)
        except TelegramAPIError:
            # Already deleted, or too old to delete
            pass

    telegram_id = message.users_shared.users[0].user_id
    user = await container.user_service.get_by_telegram_id(telegram_id)
    if not user or not user.is_verified:
        await message.answer(
            i18n.get("search-contact-not-found"), reply_markup=ReplyKeyboardRemove()
        )
        return

    # A message carries one markup: the first removes the picker, the card has its own
    await message.answer(
        i18n.get("search-contact-found"), reply_markup=ReplyKeyboardRemove()
    )
    # A block hides the Telegram link, not the student
    visibility = await container.notification_service.visibility(str(db_user.id), user)
    text, keyboard = await render_id_post(
        container, bot, user, i18n, linkable=visibility.telegram_linkable
    )
    await message.answer(text=text, reply_markup=keyboard, parse_mode=ParseMode.HTML)


@router.message(Command(commands=["find", "search"]))
async def search_unverified(message: Message, i18n: I18nContext) -> None:
    """Search is never anonymous."""
    await message.reply(i18n.get("notify-not-registered"))
