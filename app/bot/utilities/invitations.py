"""Invitation letters: the student's /invite and the resend an administrator asks."""

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import sentry_sdk

from app.bootstrap import Container
from app.domain.user.user import User
from app.infrastructure.mailer.client import DeliveryUnknownError

from bson import ObjectId

SUBJECT = "21ID Invitation"
LIFETIME = timedelta(days=7)


async def send_invitation(  # noqa: C901
    container: Container, user: User, inviter: str | None, request_id: str | None = None
) -> str | None:
    """Store a fresh invite token, mail its link and keep the letter.

    `user` is the unverified profile, stored or new. The token is stored first,
    so a mailed link always works; a letter that did not go puts back what was
    there. Returns an error code, None on success; "unconfirmed" means the letter
    may have arrived, so its token stays.
    """
    users = container.user_service
    token = uuid.uuid4().hex
    user_id = user.id
    previous, previous_expires_at = user.invite_otp, user.invite_expires_at
    user.invite_otp = token
    user.invite_expires_at = datetime.now(UTC) + LIFETIME
    try:
        if user_id:
            await users.renew_invite(user)
        else:
            await users.upsert(user)
            stored = await users.get_by_nickname(user.nickname)
            assert stored
    except Exception as e:
        sentry_sdk.capture_exception(e)
        return "store_failed"

    letters = container.mongo.db["mail_messages"]
    letter_id = str(uuid.uuid4())
    letter: dict[str, Any] = {
        "_id": letter_id,
        "nickname": user.nickname,
        "user_id": ObjectId(user_id or stored.id),
        "kind": "invitation",
        "subject": SUBJECT,
        "status": "queued",
        "created_at": datetime.now(UTC),
    }
    if inviter:
        letter["inviter"] = inviter
    # The web lists a resend as its letter once one exists
    if request_id:
        letter["request_id"] = request_id

    error = None
    try:
        letter["html"] = container.mail_client.render(
            "invite.html",
            {
                "username": user.nickname,
                "verification_code": token,
                "invitee_nickname": inviter or "21ID",
            },
        )
        await letters.insert_one(letter)
        rejected, _ = await container.mail_client.send_mail_html(
            to=f"{user.nickname}@student.21-school.ru",
            subject=SUBJECT,
            message_html=letter["html"],
        )
        if rejected:
            error = "smtp_rejected"
    except DeliveryUnknownError as e:
        sentry_sdk.capture_exception(e)
        error = "unconfirmed"
    except Exception as e:
        sentry_sdk.capture_exception(e)
        error = "smtp_failed"

    update: dict[str, Any] = {"status": "failed" if error else "sent"}
    if error:
        update["error_code"] = error
        if error != "unconfirmed":
            if user_id:
                await users.restore_invite(
                    user.nickname, token, previous, previous_expires_at
                )
            else:
                await users.delete_invited(user.nickname, token)
    else:
        update["sent_at"] = datetime.now(UTC)
    await letters.update_one({"_id": letter_id}, {"$set": update})
    return error
