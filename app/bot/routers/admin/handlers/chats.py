from secrets import randbelow

from app.bootstrap import Container
from app.bot.i18n.core import I18nContext
from app.bot.routers.admin.callback import (
    AddChat,
    AdminMenu,
    ChatPage,
    RemoveChat,
    SelectChat,
)
from app.bot.routers.admin.keyboards import chats as chats_kb
from app.bot.routers.admin.router import router
from app.bot.routers.admin.states import AdminChatStates
from app.bot.utilities import reply_edit

from aiogram import Bot, F
from aiogram.enums import ChatType
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError
from aiogram.filters import Command, IS_MEMBER, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message, ReplyKeyboardRemove

PAGE_SIZE = 10


@router.message(Command("admin"))
@router.callback_query(AdminMenu.filter())
async def admin_menu(request: Message | CallbackQuery, i18n: I18nContext) -> None:
    """Open the private administration menu."""
    if isinstance(request, CallbackQuery):
        await request.answer()

    await reply_edit.answer(
        request, text=i18n.get("admin-chat-menu"), reply_markup=chats_kb.get(i18n)
    )


@router.callback_query(AddChat.filter())
async def add_chat(
    callback: CallbackQuery, state: FSMContext, i18n: I18nContext
) -> None:
    """Start a fresh Telegram group selection."""
    current_state = await state.get_state()
    if current_state not in (None, AdminChatStates.selecting.state):
        await callback.answer(i18n.get("admin-chat-action-busy"), show_alert=True)
        return

    if not isinstance(callback.message, Message):
        return

    request_id = randbelow(2**31)
    await state.set_state(AdminChatStates.selecting)
    await state.update_data(admin_chat_request_id=request_id)
    await callback.answer()
    await callback.message.answer(
        i18n.get("admin-chat-add-prompt"),
        reply_markup=chats_kb.get_picker(i18n, request_id),
    )


@router.message(Command("cancel"), StateFilter(AdminChatStates.selecting))
async def cancel_add(message: Message, state: FSMContext, i18n: I18nContext) -> None:
    """Cancel the group picker and remove its keyboard."""
    await state.clear()
    await message.answer(i18n.get("cancel-success"), reply_markup=ReplyKeyboardRemove())


@router.message(F.chat_shared, StateFilter(AdminChatStates.selecting))
async def add_selected_chat(
    message: Message,
    state: FSMContext,
    container: Container,
    bot: Bot,
    i18n: I18nContext,
) -> None:
    """Enable the shared group if the bot is still one of its members."""
    selected = message.chat_shared
    if selected is None or selected.request_id != await state.get_value(
        "admin_chat_request_id"
    ):
        await message.answer(i18n.get("admin-chat-picker-expired"))
        return

    await state.clear()
    try:
        chat = await bot.get_chat(selected.chat_id)
        member = await bot.get_chat_member(selected.chat_id, bot.id)
    except TelegramBadRequest, TelegramForbiddenError:
        await message.answer(
            i18n.get("admin-chat-unavailable"), reply_markup=ReplyKeyboardRemove()
        )
        return

    if chat.type not in (ChatType.GROUP, ChatType.SUPERGROUP) or not IS_MEMBER.check(
        member=member
    ):
        await message.answer(
            i18n.get("admin-chat-unavailable"), reply_markup=ReplyKeyboardRemove()
        )
        return

    registered = await container.chat_service.register(chat.id, chat.title)
    await message.answer(
        i18n.get("admin-chat-added", title=registered.title or registered.chat_id),
        reply_markup=ReplyKeyboardRemove(),
    )


@router.callback_query(ChatPage.filter())
async def list_chats(
    callback: CallbackQuery,
    callback_data: ChatPage,
    container: Container,
    i18n: I18nContext,
) -> None:
    """Show one page of registered chats."""
    if not isinstance(callback.message, Message):
        return

    page = callback_data.page
    chats = [
        chat
        async for chat in container.chat_service.get_all(
            offset=page * PAGE_SIZE, limit=PAGE_SIZE + 1
        )
    ]
    keyboard = chats_kb.get_list(i18n, chats[:PAGE_SIZE], page, len(chats) > PAGE_SIZE)
    text = i18n.get("admin-chat-list" if chats else "admin-chat-list-empty")
    await callback.answer()
    await callback.message.edit_text(text, reply_markup=keyboard)


@router.callback_query(SelectChat.filter())
async def select_chat(
    callback: CallbackQuery,
    callback_data: SelectChat,
    container: Container,
    i18n: I18nContext,
) -> None:
    """Ask for explicit confirmation before removing a chat."""
    if not isinstance(callback.message, Message):
        return

    chat = await container.chat_service.get_by_telegram_id(callback_data.chat_id)
    if chat is None or chat.id is None:
        await callback.answer(i18n.get("admin-chat-missing"), show_alert=True)
        return

    keyboard = chats_kb.get_confirmation(i18n, chat, callback_data.page)
    await callback.answer()
    await callback.message.edit_text(
        i18n.get("admin-chat-confirm-remove", title=chat.title or chat.chat_id),
        reply_markup=keyboard,
    )


@router.callback_query(RemoveChat.filter())
async def remove_chat(
    callback: CallbackQuery,
    callback_data: RemoveChat,
    container: Container,
    i18n: I18nContext,
) -> None:
    """Remove the confirmed chat from 21ID."""
    if not isinstance(callback.message, Message):
        return

    removed = await container.chat_service.remove(
        callback_data.chat_id, expected_id=callback_data.record_id
    )
    text = i18n.get("admin-chat-removed" if removed else "admin-chat-missing")
    await callback.answer()
    await callback.message.edit_text(text, reply_markup=chats_kb.get(i18n))
