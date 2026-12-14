from datetime import datetime, timedelta, UTC

from app.domain.user.user import User


async def test_persist_notification_and_expiring_pauses(
    container, migrated_mongo, user_service, campus
):
    await user_service.upsert(
        User(login="sender", campus=campus, telegram_id=10, is_verified=True)
    )
    await user_service.upsert(
        User(login="student", campus=campus, telegram_id=11, is_verified=True)
    )
    sender = await user_service.get_by_nickname("sender")
    recipient = await user_service.get_by_nickname("student")
    requests = container.notification_service

    assert await requests.log_request(
        "first", sender.id, recipient.nickname, recipient.id
    )
    assert not await requests.log_request(
        "first", sender.id, recipient.nickname, recipient.id
    )
    await requests.finish("first", "recipient_muted")

    request = await migrated_mongo.notification_requests().find_one({"_id": "first"})
    assert request["sender_id"] == sender.id
    assert request["recipient_id"] == recipient.id
    assert request["status"] == "recipient_muted"
    assert request["created_at"] <= request["completed_at"]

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
