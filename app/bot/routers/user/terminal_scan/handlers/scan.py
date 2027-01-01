import io

from app.bootstrap import Container
from app.bot.i18n.core import I18nContext
from app.bot.routers.user.terminal_scan.callback import TerminalDecision
from app.bot.routers.user.terminal_scan.decode import decode_qr
from app.bot.routers.user.terminal_scan.router import router
from app.infrastructure.terminal_login import parse_link
from app.domain.user.user import User

from aiogram import Bot, F
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)

PRIVATE = F.chat.type == "private"


class Scanning(StatesGroup):
    """The student asked to scan and the next photo or link is a terminal code."""

    waiting = State()


async def _verified(container: Container, telegram_id: int) -> User | None:
    user = await container.user_service.get_by_telegram_id(telegram_id)
    return user if user is not None and user.is_verified is True else None


@router.message(PRIVATE, Command("scan"))
async def start(message: Message, state: FSMContext, i18n: I18nContext) -> None:
    """Ask for a QR photo or the pasted link."""
    await state.set_state(Scanning.waiting)
    await message.answer(i18n.get("terminal-scan-prompt"))


async def _preview(
    message: Message, container: Container, i18n: I18nContext, token: str | None
) -> None:
    if message.from_user is None:
        return
    if not token or not await _verified(container, message.from_user.id):
        await message.answer(i18n.get("terminal-scan-invalid"))
        return
    found = await container.terminal_logins.preview(token)
    if found is None:
        await message.answer(i18n.get("terminal-scan-expired"))
        return
    record, handle = found
    keyboard = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text=i18n.get("terminal-scan-approve"),
                    callback_data=TerminalDecision(action="a", handle=handle).pack(),
                ),
                InlineKeyboardButton(
                    text=i18n.get("terminal-scan-deny"),
                    callback_data=TerminalDecision(action="d", handle=handle).pack(),
                ),
            ]
        ]
    )
    origin = " · ".join(
        record[field]
        for field in ("device", "city", "country", "ip")
        if record.get(field)
    )
    await message.answer(
        i18n.get(
            "terminal-scan-preview",
            name=record["name"],
            domain=record["domain"],
            origin=origin or i18n.get("terminal-scan-origin-unknown"),
        ),
        reply_markup=keyboard,
    )


@router.message(PRIVATE, F.photo)
async def photo(
    message: Message,
    bot: Bot,
    state: FSMContext,
    container: Container,
    i18n: I18nContext,
) -> None:
    """Decode a QR photo; the largest size gives the best chance."""
    if await state.get_state() != Scanning.waiting.state:
        return
    buffer = io.BytesIO()
    await bot.download(message.photo[-1], destination=buffer)
    text = decode_qr(buffer.getvalue())
    await state.clear()
    await _preview(message, container, i18n, parse_link(text) if text else None)


@router.message(PRIVATE, F.text.regexp(r"^https://\S+/auth/scan#\S+$"))
async def link(
    message: Message, state: FSMContext, container: Container, i18n: I18nContext
) -> None:
    """Accept a pasted canonical link."""
    await state.clear()
    await _preview(message, container, i18n, parse_link(message.text or ""))


@router.callback_query(TerminalDecision.filter())
async def decide(
    callback: CallbackQuery,
    callback_data: TerminalDecision,
    container: Container,
    i18n: I18nContext,
) -> None:
    """Record the explicit decision of the verified student who pressed the button."""
    user = await _verified(container, callback.from_user.id)
    approve = callback_data.action == "a"
    done = (
        user is not None
        and callback_data.action in {"a", "d"}
        and await container.terminal_logins.decide(
            callback_data.handle, callback.from_user.id, user.id, approve
        )
    )
    key = (
        "terminal-scan-expired"
        if not done
        else "terminal-scan-approved" if approve else "terminal-scan-denied"
    )
    if isinstance(callback.message, Message):
        await callback.message.edit_text(i18n.get(key), reply_markup=None)
    await callback.answer()
