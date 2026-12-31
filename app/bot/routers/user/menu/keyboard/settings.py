from app.bot.routers.user.menu.callback import (
    AccountMigration,
    Menu,
    SetAppNotices,
    SetSharing,
)
from app.bot.routers.user.language.callback import ChooseLanguage
from app.bot.i18n.core import I18nContext
from app.domain.notification.service import ContactKind

from aiogram.utils.keyboard import (
    InlineKeyboardBuilder,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
)


def get(
    i18n: I18nContext, sharing: dict[ContactKind, bool], app_notices: bool
) -> InlineKeyboardMarkup:
    """Creating inline keyboard for settings page."""
    builder = InlineKeyboardBuilder()

    for kind, shared in sharing.items():
        label = i18n.get(f"setting-{kind}")
        builder.row(
            InlineKeyboardButton(
                text=f"{'👁' if shared else '🙈'} {label}",
                callback_data=SetSharing(kind=kind, shared=not shared).pack(),
            )
        )
    builder.row(
        InlineKeyboardButton(
            text=f"{'🔔' if app_notices else '🔕'} {i18n.get('setting-app-notices')}",
            callback_data=SetAppNotices(enabled=not app_notices).pack(),
        )
    )
    builder.row(
        InlineKeyboardButton(
            text=i18n.get("btn-language"),
            callback_data=ChooseLanguage(back_to="settings").pack(),
        )
    )
    builder.row(
        InlineKeyboardButton(
            text=i18n.get("btn-account-migration"),
            callback_data=AccountMigration().pack(),
        )
    )
    builder.row(
        InlineKeyboardButton(text=i18n.get("btn-back"), callback_data=Menu().pack())
    )

    return builder.as_markup()
