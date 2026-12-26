from app.bot.i18n.core import I18nContext
from app.bot.routers.user.feedback.callback import (
    CancelFeedback,
    HelpReply,
    ReviewSuggestion,
    SkipNote,
)
from app.bot.routers.user.menu.callback import Menu

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder


def cancel(i18n: I18nContext) -> InlineKeyboardMarkup:
    """Keyboard of a form step."""
    builder = InlineKeyboardBuilder()
    builder.button(text=i18n.get("btn-feedback-cancel"), callback_data=CancelFeedback())
    return builder.as_markup()


def note(i18n: I18nContext) -> InlineKeyboardMarkup:
    """Keyboard of the optional note step."""
    builder = InlineKeyboardBuilder()
    builder.button(text=i18n.get("btn-suggest-skip"), callback_data=SkipNote())
    builder.button(text=i18n.get("btn-feedback-cancel"), callback_data=CancelFeedback())
    builder.adjust(1)
    return builder.as_markup()


def back(i18n: I18nContext) -> InlineKeyboardMarkup:
    """Return to the main menu."""
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(text=i18n.get("btn-back"), callback_data=Menu().pack())
    )
    return builder.as_markup()


def reply(i18n: I18nContext, user_id: int, lang: str) -> InlineKeyboardMarkup:
    """Admin button under a question."""
    builder = InlineKeyboardBuilder()
    builder.button(
        text=i18n.get("btn-admin-help-reply"),
        callback_data=HelpReply(user_id=user_id, lang=lang),
    )
    return builder.as_markup()


def review(i18n: I18nContext, suggestion_id: str) -> InlineKeyboardMarkup:
    """Admin buttons under a new suggestion."""
    builder = InlineKeyboardBuilder()
    builder.button(
        text=i18n.get("btn-admin-suggest-approve"),
        callback_data=ReviewSuggestion(approve=True, id=suggestion_id),
    )
    builder.button(
        text=i18n.get("btn-admin-suggest-reject"),
        callback_data=ReviewSuggestion(approve=False, id=suggestion_id),
    )
    return builder.as_markup()
