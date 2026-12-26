import asyncio
from secrets import token_hex

from app.bootstrap import Container
from app.bot.i18n.core import I18nContext
from app.bot.routers.admin.callback import (
    MassForwardCancel,
    MassForwardConfirm,
    MassForwardStart,
)
from app.bot.routers.admin.router import router
from app.bot.routers.admin.states import AdminMassForwardStates
from app.domain.mass_forward.delivery import deliver

from aiogram import Bot, F
from aiogram.enums import ChatType
from aiogram.filters import Command, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message
from aiogram.utils.keyboard import InlineKeyboardBuilder

# Serializes confirmations; only one mass forward may run at a time.
_lock = asyncio.Lock()
_running = False
_tasks: set[asyncio.Task[None]] = set()


def running() -> bool:
    """Whether this process is forwarding to everyone right now."""
    return _running


def _confirmation(i18n: I18nContext, token: str) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.button(
        text=i18n.get("btn-admin-mass-forward-confirm"),
        callback_data=MassForwardConfirm(token=token),
    )
    builder.button(
        text=i18n.get("btn-admin-mass-forward-cancel"),
        callback_data=MassForwardCancel(token=token),
    )
    builder.adjust(1)
    return builder.as_markup()


@router.callback_query(MassForwardStart.filter())
async def start(callback: CallbackQuery, state: FSMContext, i18n: I18nContext) -> None:
    """Ask for the message to forward."""
    await callback.answer()
    await state.clear()
    await state.set_state(AdminMassForwardStates.waiting_message)
    if isinstance(callback.message, Message):
        await callback.message.answer(i18n.get("admin-mass-forward-prompt"))


@router.message(
    Command("cancel"),
    StateFilter(
        AdminMassForwardStates.waiting_message, AdminMassForwardStates.confirming
    ),
)
async def cancel_command(
    message: Message, state: FSMContext, i18n: I18nContext
) -> None:
    """Leave the flow with /cancel."""
    await state.clear()
    await message.answer(i18n.get("admin-mass-forward-cancelled"))


@router.message(
    StateFilter(AdminMassForwardStates.waiting_message),
    F.text.is_(None) | ~F.text.startswith("/"),
)
async def receive_message(
    message: Message, state: FSMContext, container: Container, i18n: I18nContext
) -> None:
    """Remember the message and ask for explicit confirmation."""
    count = len(await container.user_service.linked_telegram_ids())
    if not count:
        await state.clear()
        await message.answer(i18n.get("admin-mass-forward-empty"))
        return

    token = token_hex(8)
    await state.set_state(AdminMassForwardStates.confirming)
    await state.update_data(
        mass_forward_token=token,
        mass_forward_chat_id=message.chat.id,
        mass_forward_message_id=message.message_id,
    )
    await message.reply(
        i18n.get("admin-mass-forward-preview", count=count),
        reply_markup=_confirmation(i18n, token),
    )


@router.callback_query(MassForwardCancel.filter())
async def cancel(
    callback: CallbackQuery,
    callback_data: MassForwardCancel,
    state: FSMContext,
    i18n: I18nContext,
) -> None:
    """Drop the prepared message if this button belongs to the pending flow."""
    data = await state.get_data()
    if (
        await state.get_state() != AdminMassForwardStates.confirming.state
        or data.get("mass_forward_token") != callback_data.token
    ):
        await callback.answer(i18n.get("admin-mass-forward-expired"), show_alert=True)
        return
    await state.clear()
    await callback.answer()
    if isinstance(callback.message, Message):
        await callback.message.edit_text(i18n.get("admin-mass-forward-cancelled"))


@router.callback_query(MassForwardConfirm.filter())
async def confirm(
    callback: CallbackQuery,
    callback_data: MassForwardConfirm,
    state: FSMContext,
    container: Container,
    bot: Bot,
    i18n: I18nContext,
) -> None:
    """Recheck permissions, consume the confirmation once and start sending."""
    global _running
    message = callback.message
    if (
        not isinstance(message, Message)
        or message.chat.type != ChatType.PRIVATE
        or callback.from_user.id != container.admin_id
        or message.chat.id != container.admin_id
    ):
        await callback.answer()
        return

    async with _lock:
        data = await state.get_data()
        if (
            await state.get_state() != AdminMassForwardStates.confirming.state
            or data.get("mass_forward_token") != callback_data.token
        ):
            await callback.answer(
                i18n.get("admin-mass-forward-expired"), show_alert=True
            )
            return
        if _running:
            await callback.answer(i18n.get("admin-mass-forward-busy"), show_alert=True)
            return
        _running = True

    source_chat_id: int = data["mass_forward_chat_id"]
    source_message_id: int = data["mass_forward_message_id"]
    try:
        await state.clear()
        await callback.answer()
        recipients = await container.user_service.linked_telegram_ids()
        await message.edit_text(
            i18n.get("admin-mass-forward-started", count=len(recipients))
        )
        task = asyncio.create_task(
            _run(bot, message, i18n, recipients, source_chat_id, source_message_id)
        )
        _tasks.add(task)
        task.add_done_callback(_tasks.discard)
    except BaseException:
        _running = False
        raise


async def _run(
    bot: Bot,
    message: Message,
    i18n: I18nContext,
    recipients: list[int],
    source_chat_id: int,
    source_message_id: int,
) -> None:
    global _running
    try:
        report = await deliver(
            recipients,
            lambda telegram_id: bot.forward_message(
                chat_id=telegram_id,
                from_chat_id=source_chat_id,
                message_id=source_message_id,
            ),
        )
        await message.answer(
            i18n.get(
                "admin-mass-forward-done",
                sent=report.sent,
                unreachable=report.unreachable,
                failed=report.failed,
                retries=report.retries,
            )
        )
    finally:
        _running = False
