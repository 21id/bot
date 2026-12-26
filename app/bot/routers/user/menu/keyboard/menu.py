from app.bot.routers.admin.callback import AdminMenu
from app.bot.routers.user.menu.callback import GetCommunities, Settings
from app.bot.routers.user.feedback.callback import StartHelp
from app.bot.i18n.core import I18nContext

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, WebAppInfo
from aiogram.utils.keyboard import InlineKeyboardBuilder


def registered(i18n: I18nContext) -> InlineKeyboardMarkup:
    """Lead a new student to photo, contacts and card, above the main menu."""
    onboarding = InlineKeyboardButton(
        text=i18n.get("btn-onboarding"),
        web_app=WebAppInfo(url="https://app.21id.uz/onboarding"),
    )
    return InlineKeyboardMarkup(
        inline_keyboard=[[onboarding], *get(i18n).inline_keyboard]
    )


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

    builder.row(
        InlineKeyboardButton(
            text=i18n.get("btn-help"), callback_data=StartHelp().pack()
        )
    )

    if is_admin:
        builder.row(
            InlineKeyboardButton(
                text=i18n.get("btn-admin-menu"), callback_data=AdminMenu().pack()
            )
        )

    return builder.as_markup()
