from app.bot.routers.admin.callback import AdminMenu
from app.bot.routers.user.menu.callback import GetCommunities, Settings
from app.bot.i18n.core import I18nContext

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, WebAppInfo
from aiogram.utils.keyboard import InlineKeyboardBuilder


def get(i18n: I18nContext, is_admin: bool = False) -> InlineKeyboardMarkup:
    """Creating inline keyboard for menu message."""
    builder = InlineKeyboardBuilder()

    builder.row(
        InlineKeyboardButton(
            text=i18n.get("btn-list-communities"), callback_data=GetCommunities().pack()
        )
    )

    builder.row(
        InlineKeyboardButton(
            text=i18n.get("btn-settings"), callback_data=Settings().pack()
        )
    )

    builder.row(
        InlineKeyboardButton(
            text=i18n.get("btn-web-app"), web_app=WebAppInfo(url="https://app.21id.uz")
        )
    )

    if is_admin:
        builder.row(
            InlineKeyboardButton(
                text=i18n.get("btn-admin-menu"), callback_data=AdminMenu().pack()
            )
        )

    return builder.as_markup()
