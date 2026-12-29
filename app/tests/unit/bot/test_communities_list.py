from unittest.mock import AsyncMock, MagicMock

from app.bot.routers.user.menu.callback import CommunitiesPage, CommunityView
from app.bot.routers.user.menu.handlers import communities_list as handlers
from app.bot.routers.user.menu.keyboard import communities_list as communities_list_kb
from app.domain.chat.chat import Chat


def _chats(count):
    return [
        Chat(
            chat_id=-i,
            community_id=f"id-{i:02}",
            title=f"Club {i:02}",
            visibility="public",
        )
        for i in range(count)
    ]


def _buttons(markup):
    return [button for row in markup.inline_keyboard for button in row]


def _views(markup):
    return [
        CommunityView.unpack(b.callback_data)
        for b in _buttons(markup)
        if (b.callback_data or "").startswith("com_view")
    ]


def _pages(markup):
    return {
        b.text: CommunitiesPage.unpack(b.callback_data).page
        for b in _buttons(markup)
        if b.text in ("◀️", "▶️")
    }


def test_first_page(i18n):
    markup = communities_list_kb.get(i18n, _chats(17))

    assert [v.id for v in _views(markup)] == [f"id-{i:02}" for i in range(8)]
    assert _pages(markup) == {"▶️": 1}


def test_last_page_and_back_keeps_it(i18n):
    chats = _chats(17)
    markup = communities_list_kb.get(i18n, chats, 2)

    assert [(v.id, v.page) for v in _views(markup)] == [("id-16", 2)]
    assert _pages(markup) == {"◀️": 1}
    back = communities_list_kb.details(i18n, None, 2, False)
    assert CommunitiesPage.unpack(_buttons(back)[-1].callback_data).page == 2


def test_empty_list_has_no_pages(i18n):
    markup = communities_list_kb.get(i18n, [])

    assert _views(markup) == []
    assert _pages(markup) == {}


def test_stale_page_shows_the_last_one(i18n):
    markup = communities_list_kb.get(i18n, _chats(9), 7)

    assert [v.id for v in _views(markup)] == ["id-08"]


async def test_stale_search_button_shows_sorted_full_list(i18n):
    async def visible(user_id, everything):
        for chat in reversed(_chats(3)):
            yield chat

    container = MagicMock()
    container.chat_service.get_visible = visible
    state = AsyncMock()
    state.get_value.return_value = None
    callback = AsyncMock()

    await handlers.communities_page(
        callback, CommunitiesPage(page=4, search=True), container, state, i18n, None
    )

    markup = callback.message.edit_text.await_args.kwargs["reply_markup"]
    assert [v.id for v in _views(markup)] == ["id-00", "id-01", "id-02"]
    assert not any(v.search for v in _views(markup))
