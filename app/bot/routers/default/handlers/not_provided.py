from app.bot.routers.default.router import router
from app.bot.i18n.core import I18nContext

from aiogram import F
from aiogram.filters import StateFilter
from aiogram.types import CallbackQuery


@router.callback_query(StateFilter("*"), F.data == "not_provided")
async def not_provided(callback: CallbackQuery, i18n: I18nContext) -> None:
    """Handle requests of 'this is not provided'."""
    await callback.answer(i18n.get("not-provided"))
