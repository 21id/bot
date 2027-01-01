from app.bot.i18n.core import I18nContext
from app.bot.routers.user.feedback.callback import StartSuggest
from app.bot.routers.user.menu.callback import (
    CommunitiesPage,
    CommunityView,
    Menu,
    SearchCommunities,
)
from app.domain.chat.chat import Chat

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder

PAGE_SIZE = 8


def get(
    i18n: I18nContext, chats: list[Chat], page: int = 0, search: bool = False
) -> InlineKeyboardMarkup:
    """Creating inline keyboard for one page of communities."""
    pages = max(1, -(-len(chats) // PAGE_SIZE))
    # Buttons of old messages may point past the end of a shorter list
    page = min(max(page, 0), pages - 1)
    builder = InlineKeyboardBuilder()

    for chat in chats[page * PAGE_SIZE : (page + 1) * PAGE_SIZE]:
        view = CommunityView(id=str(chat.community_id), page=page, search=search)
        builder.row(
            InlineKeyboardButton(
                text=f"{'' if chat.visibility == 'public' else '🔒 '}{chat.title}",
                callback_data=view.pack(),
            )
        )

    if pages > 1:
        nav = []
        if page > 0:
            previous = CommunitiesPage(page=page - 1, search=search)
            nav.append(InlineKeyboardButton(text="◀️", callback_data=previous.pack()))
        nav.append(
            InlineKeyboardButton(text=f"{page + 1}/{pages}", callback_data="none")
        )
        if page < pages - 1:
            following = CommunitiesPage(page=page + 1, search=search)
            nav.append(InlineKeyboardButton(text="▶️", callback_data=following.pack()))
        builder.row(*nav)

    builder.row(
        InlineKeyboardButton(
            text=i18n.get("btn-community-search"),
            callback_data=SearchCommunities().pack(),
        )
    )
    if search:
        builder.row(
            InlineKeyboardButton(
                text=i18n.get("btn-community-all"),
                callback_data=CommunitiesPage().pack(),
            )
        )
    builder.row(
        InlineKeyboardButton(
            text=i18n.get("btn-community-suggest"),
            callback_data=StartSuggest().pack(),
        )
    )
    builder.row(
        InlineKeyboardButton(text=i18n.get("btn-back"), callback_data=Menu().pack())
    )

    return builder.as_markup()


def details(
    i18n: I18nContext, link: str | None, page: int, search: bool
) -> InlineKeyboardMarkup:
    """Creating inline keyboard for one community."""
    builder = InlineKeyboardBuilder()

    if link:
        builder.row(InlineKeyboardButton(text=i18n.get("btn-community-join"), url=link))
    builder.row(
        InlineKeyboardButton(
            text=i18n.get("btn-back"),
            callback_data=CommunitiesPage(page=page, search=search).pack(),
        )
    )

    return builder.as_markup()
