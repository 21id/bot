from datetime import datetime, timedelta, UTC

from app.domain.user.user import User


async def test_expiring_pauses_survive_a_profile_save(user_service, campus):
    await user_service.upsert(
        User(login="student", campus=campus, telegram_id=11, is_verified=True)
    )
    recipient = await user_service.get_by_nickname("student")

    until = datetime.now(UTC) + timedelta(minutes=15)
    await user_service.pause_notifications(recipient.id, "receive", until)
    # Saving a profile loaded before the moderation update must preserve the pause.
    await user_service.upsert(recipient)
    stored = await user_service.get_by_nickname("student")
    assert abs(stored.notification_receive_paused_until - until) < timedelta(
        milliseconds=1
    )
    assert stored.notification_send_paused_until is None

    await user_service.pause_notifications(recipient.id, "receive", None)
    assert (
        await user_service.get_by_nickname("student")
    ).notification_receive_paused_until is None
