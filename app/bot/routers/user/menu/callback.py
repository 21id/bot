from typing import Literal

from aiogram.filters.callback_data import CallbackData


class GetCommunities(CallbackData, prefix="menu_communities"):
    """CallbackData object for getting communities from menu."""

    pass


class CommunitiesPage(CallbackData, prefix="com_page"):
    """CallbackData object for opening a page of communities."""

    page: int = 0
    search: bool = False


class CommunityView(CallbackData, prefix="com_view"):
    """CallbackData object for community details; remembers the page to return to."""

    id: str
    page: int
    search: bool


class SearchCommunities(CallbackData, prefix="com_search"):
    """CallbackData object for starting a community search."""


class Menu(CallbackData, prefix="menu_get"):
    """CallbackData object for getting back to menu."""

    pass


class AccountMigration(CallbackData, prefix="menu_migration"):
    """CallbackData object for starting account migration from menu."""

    pass


class Settings(CallbackData, prefix="menu_settings"):
    """CallbackData object for opening settings from menu."""

    pass


class ToggleSharing(CallbackData, prefix="set_share"):
    """A settings button without a target value; it only refreshes the screen."""

    kind: Literal["telegram", "phone", "other"]


class ToggleAppNotices(CallbackData, prefix="set_notices"):
    """A settings button without a target value; it only refreshes the screen."""


class SetSharing(CallbackData, prefix="set_vis"):
    """Show or hide one contact kind from other students."""

    kind: Literal["telegram", "phone", "other"]
    shared: bool


class SetAppNotices(CallbackData, prefix="set_app"):
    """Turn notices from apps on or off."""

    enabled: bool
