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
from app.domain.user.user import User

from aiogram import F
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message

QUERY_LIMIT = 80


def _viewer(
    event: CallbackQuery | Message, container: Container, db_user: User | None
) -> tuple[str | None, bool]:
    """The verified student's id, and whether this is the bot administrator."""
    user_id = str(db_user.id) if db_user and db_user.is_verified else None
    admin = event.from_user is not None and event.from_user.id == container.admin_id
    return user_id, admin


async def _communities(
    container: Container, viewer: tuple[str | None, bool], query: str = ""
) -> list[Chat]:
    """Communities the viewer may find matching every word, sorted by title."""
    words = query.casefold().split()
    chats = []
    async for chat in container.chat_service.get_visible(*viewer):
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
    db_user: User | None,
    page: int = 0,
    search: bool = False,
) -> None:
    await state.set_state(None)
    query = (await state.get_value("community_query")) if search else None
    # The stored query expires: an old search button then shows the full list
    search = bool(query)
    viewer = _viewer(callback, container, db_user)
    chats = await _communities(container, viewer, query or "")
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
    db_user: User | None,
) -> None:
    """Show the first page of communities."""
    await callback.answer()
    await _show_page(callback, container, state, i18n, db_user)


@router.callback_query(CommunitiesPage.filter())
async def communities_page(
    callback: CallbackQuery,
    callback_data: CommunitiesPage,
    container: Container,
    state: FSMContext,
    i18n: I18nContext,
    db_user: User | None,
) -> None:
    """Turn the page or come back from a community."""
    await callback.answer()
    await _show_page(
        callback,
        container,
        state,
        i18n,
        db_user,
        callback_data.page,
        callback_data.search,
    )


@router.callback_query(CommunityView.filter())
async def community(
    callback: CallbackQuery,
    callback_data: CommunityView,
    container: Container,
    state: FSMContext,
    i18n: I18nContext,
    db_user: User | None,
) -> None:
    """Show details of one community."""
    chat = await container.chat_service.get_by_community_id(callback_data.id)
    user_id, admin = _viewer(callback, container, db_user)
    shared = chat is not None and (
        chat.visibility == "public"
        or await container.chat_service.is_insider(chat, user_id)
    )
    if not chat or not chat.is_configured or not (shared or admin):
        await callback.answer(i18n.get("communities-gone"), show_alert=True)
        await _show_page(
            callback,
            container,
            state,
            i18n,
            db_user,
            callback_data.page,
            callback_data.search,
        )
        return

    await callback.answer()
    text = "\n\n".join(filter(None, (chat.title, chat.description)))
    link = chat.telegram_link if shared else None
    if not link:
        text += "\n\n" + i18n.get("communities-no-link")
    keyboard = communities_list_kb.details(
        i18n, link, callback_data.page, callback_data.search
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
    message: Message,
    container: Container,
    state: FSMContext,
    i18n: I18nContext,
    db_user: User | None,
) -> None:
    """Show communities matching the query."""
    query = message.text.strip()[:QUERY_LIMIT]
    await state.set_state(None)
    await state.update_data(community_query=query)
    chats = await _communities(container, _viewer(message, container, db_user), query)
    key = "communities-search-results" if chats else "communities-search-empty"
    await message.answer(
        i18n.get(key, query=query),
        reply_markup=communities_list_kb.get(i18n, chats, search=True),
    )
