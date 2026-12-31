from app.bootstrap import Container
from app.domain.user.user import User
from app.bot.routers.user.invite.router import router
from app.bot.routers.user.invite.callback import InviteStudent
from app.bot.i18n.core import I18nContext
from app.bot.utilities.invitations import send_invitation

from aiogram.types import CallbackQuery


@router.callback_query(InviteStudent.filter())
async def invite_student(  # noqa: C901
    callback: CallbackQuery,
    callback_data: InviteStudent,
    container: Container,
    i18n: I18nContext,
) -> None:
    """Send 21ID invitation email to School 21 student."""
    invitee_user = await container.user_service.get_by_telegram_id(
        callback.from_user.id
    )
    if not invitee_user or not invitee_user.is_verified:
        await callback.answer(i18n.get("invite-not-verified"), show_alert=True)
        return

    login = callback_data.invited_login.lower()

    user = await container.user_service.get_by_nickname(login)

    # Do not allow user to send multiple invitations
    if user and not user.invite_expired:
        await callback.answer(i18n.get("invite-already-exists"), show_alert=True)
        return

    rl_key = f"rl:invite:{callback.from_user.id}"
    if not await container.redis.set(rl_key, 1, nx=True, ex=60):
        seconds = await container.redis.ttl(rl_key)
        await callback.answer(
            i18n.get("rate-limited", seconds=seconds), show_alert=True
        )
        return

    rl_login_key = f"rl:invite-login:{login}"
    if not await container.redis.set(rl_login_key, 1, nx=True, ex=86400):
        seconds = await container.redis.ttl(rl_login_key)
        await callback.answer(
            i18n.get("rate-limited", seconds=seconds), show_alert=True
        )
        return

    # A failed attempt must not lock the student for a day
    try:
        student = await container.s21api_client.get_student_by_nickname(login)

        # If student is present in School 21 API but not already registered
        error: str | None = "not_found"
        if student:
            invited = user or User(
                **student.model_dump(), is_verified=False, telegram_id=None
            )
            error = await send_invitation(container, invited, invitee_user.nickname)
    except Exception:
        await container.redis.delete(rl_login_key)
        raise

    if error or not student:
        # A letter that may have arrived keeps the day's lock
        if error != "unconfirmed":
            await container.redis.delete(rl_login_key)
        nickname = student.login if student else login
        await callback.answer(
            i18n.get("invite-failed", nickname=nickname), show_alert=True
        )
        return

    await callback.answer(
        i18n.get("invite-sent", nickname=student.login), show_alert=True
    )
