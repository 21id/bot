from app.bootstrap import Container
from app.bot.i18n.core import I18nContext
from app.bot.routers.user.report.alert import report
from app.bot.routers.user.search.callback import DelegatedReply, PeerReply
from app.bot.routers.user.report.router import router
from app.bot.routers.user.search.delivery import RESULT_KEYS, ask
from app.domain.user.user import User

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError
from aiogram.types import CallbackQuery


async def _seen(
    container: Container,
    bot: Bot,
    action_id: str,
    me: User,
    sender_id: str,
    i18n: I18nContext,
) -> str:
    """Tell the sender once that their message was read."""
    if not await container.notification_service.mark_once(
        action_id, str(me.id), "seen_at"
    ):
        return i18n.get("peer-seen-already")
    sender = await container.user_service.get_by_id(sender_id)
    if not sender or not sender.telegram_id:
        await container.notification_service.unmark(action_id, "seen_at")
        return i18n.get("peer-seen-undelivered")
    their = container.i18n_core.get_context(sender.language or "en")
    try:
        await bot.send_message(
            sender.telegram_id, their.get("peer-seen", nickname=me.nickname)
        )
    except TelegramAPIError:
        await container.notification_service.unmark(action_id, "seen_at")
        return i18n.get("peer-seen-retry")
    return i18n.get("peer-seen-ok")


@router.callback_query(PeerReply.filter())
async def peer_reply(
    callback: CallbackQuery,
    callback_data: PeerReply,
    container: Container,
    bot: Bot,
    i18n: I18nContext,
) -> None:
    """Act on the buttons under another student's message."""
    service = container.notification_service
    me = await container.user_service.get_by_telegram_id(callback.from_user.id)
    action = (
        await service.get_action(callback_data.action_id, str(me.id)) if me else None
    )
    if not me or not action:
        await callback.answer(i18n.get("peer-action-gone"), show_alert=True)
        return
    sender_id = str(action["from_user_id"])

    if callback_data.op == "seen":
        text = await _seen(container, bot, action["_id"], me, sender_id, i18n)
    elif callback_data.op == "report":
        text = i18n.get(
            await report(container, bot, str(me.id), sender_id, callback_data.action_id)
        )
    elif callback_data.op == "block":
        await service.block(str(me.id), "user", sender_id)
        text = i18n.get("peer-blocked")
    else:
        sender = await container.user_service.get_by_id(sender_id)
        if action.get("shared_at"):
            text = i18n.get("peer-shared-already")
        elif not sender:
            text = i18n.get("peer-result-not-found")
        else:
            result = await ask(
                container,
                bot,
                "share_contact",
                me,
                sender,
                action.get("community_id"),
            )
            outcome, seconds = result or ("unavailable", 0)
            if outcome in ("delivered", "queued"):
                await service.mark_once(action["_id"], str(me.id), "shared_at")
                key = "peer-shared" if outcome == "delivered" else RESULT_KEYS[outcome]
                text = i18n.get(key, nickname=sender.nickname)
            else:
                text = i18n.get(
                    RESULT_KEYS[outcome], nickname=sender.nickname, seconds=seconds
                )
    await callback.answer(text, show_alert=True)


@router.callback_query(DelegatedReply.filter())
async def delegated_reply(
    callback: CallbackQuery,
    callback_data: DelegatedReply,
    container: Container,
    bot: Bot,
    i18n: I18nContext,
) -> None:
    """Report or block from under an app's message."""
    service = container.notification_service
    me = await container.user_service.get_by_telegram_id(callback.from_user.id)
    message = (
        await service.delegated(callback_data.message_id, str(me.id)) if me else None
    )
    if not me or not message:
        await callback.answer(i18n.get("peer-action-gone"), show_alert=True)
        return
    sender_id = str(message["from_user_id"])

    if callback_data.op == "report":
        text = i18n.get(
            await report(
                container,
                bot,
                str(me.id),
                sender_id,
                callback_data.message_id,
                message["app_id"],
            )
        )
    elif callback_data.op == "app":
        await service.block(str(me.id), "app", message["app_id"])
        text = i18n.get("app-blocked")
    else:
        await service.block(str(me.id), "user", sender_id)
        text = i18n.get("peer-blocked")
    await callback.answer(text, show_alert=True)
