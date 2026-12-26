from contextlib import suppress

from app.bootstrap import Container
from app.bot.i18n.core import I18nContext
from app.bot.routers.user.menu.callback import (
    CommunitiesPage,
    CommunityView,
    GetCommunities,
    SearchCommunities,
)
from app.bot.routers.user.menu.keyboard import communities_list as communities_list_kb
from app.bot.routers.user.menu.router import router
from app.bot.routers.user.menu.states import CommunityStates
from app.domain.chat.chat import Chat

from aiogram import F
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message

QUERY_LIMIT = 80


async def _communities(container: Container, query: str = "") -> list[Chat]:
    """Public communities matching every word of the query, sorted by title."""
    words = query.casefold().split()
    chats = []
    async for chat in container.chat_service.get_all_public():
        text = f"{chat.title} {chat.description or ''}".casefold()
        if all(word in text for word in words):
            chats.append(chat)
    chats.sort(key=lambda chat: (str(chat.title).casefold(), str(chat.community_id)))
    return chats


async def _edit(
    callback: CallbackQuery, text: str, keyboard: InlineKeyboardMarkup
) -> None:
    # A double tap asks to render what is already shown
    with suppress(TelegramBadRequest):
        await callback.message.edit_text(text, reply_markup=keyboard)


async def _show_page(
    callback: CallbackQuery,
    container: Container,
    state: FSMContext,
    i18n: I18nContext,
    page: int = 0,
    search: bool = False,
) -> None:
    await state.set_state(None)
    query = (await state.get_value("community_query")) if search else None
    # The stored query expires: an old search button then shows the full list
    search = bool(query)
    chats = await _communities(container, query or "")
    if search:
        key = "communities-search-results" if chats else "communities-search-empty"
        text = i18n.get(key, query=query)
    else:
        text = i18n.get("communities-text" if chats else "communities-empty")
    keyboard = communities_list_kb.get(i18n, chats, page, search)
    await _edit(callback, text, keyboard)


@router.callback_query(GetCommunities.filter())
async def communities(
    callback: CallbackQuery,
    container: Container,
    state: FSMContext,
    i18n: I18nContext,
) -> None:
    """Show the first page of public communities."""
    await callback.answer()
    await _show_page(callback, container, state, i18n)


@router.callback_query(CommunitiesPage.filter())
async def communities_page(
    callback: CallbackQuery,
    callback_data: CommunitiesPage,
    container: Container,
    state: FSMContext,
    i18n: I18nContext,
) -> None:
    """Turn the page or come back from a community."""
    await callback.answer()
    await _show_page(
        callback, container, state, i18n, callback_data.page, callback_data.search
    )


@router.callback_query(CommunityView.filter())
async def community(
    callback: CallbackQuery,
    callback_data: CommunityView,
    container: Container,
    state: FSMContext,
    i18n: I18nContext,
) -> None:
    """Show details of one community."""
    chat = await container.chat_service.get_by_community_id(callback_data.id)
    if not chat or not chat.is_public or not chat.is_configured:
        await callback.answer(i18n.get("communities-gone"), show_alert=True)
        await _show_page(
            callback, container, state, i18n, callback_data.page, callback_data.search
        )
        return

    await callback.answer()
    text = "\n\n".join(filter(None, (chat.title, chat.description)))
    if not chat.join_link:
        text += "\n\n" + i18n.get("communities-no-link")
    keyboard = communities_list_kb.details(
        i18n, chat, callback_data.page, callback_data.search
    )
    await _edit(callback, text, keyboard)


@router.callback_query(SearchCommunities.filter())
async def ask_query(
    callback: CallbackQuery, state: FSMContext, i18n: I18nContext
) -> None:
    """Ask what to search for."""
    await callback.answer()
    if callback.message is None:
        return
    await state.set_state(CommunityStates.search)
    await callback.message.answer(i18n.get("communities-search-prompt"))


@router.message(
    StateFilter(CommunityStates.search),
    F.chat.type == "private",
    F.text & ~F.text.startswith("/"),
)
async def search(
    message: Message, container: Container, state: FSMContext, i18n: I18nContext
) -> None:
    """Show communities matching the query."""
    query = message.text.strip()[:QUERY_LIMIT]
    await state.set_state(None)
    await state.update_data(community_query=query)
    chats = await _communities(container, query)
    key = "communities-search-results" if chats else "communities-search-empty"
    await message.answer(
        i18n.get(key, query=query),
        reply_markup=communities_list_kb.get(i18n, chats, search=True),
    )
