from app.bootstrap import Container
from app.domain.verification.method import VerificationMethod

from aiogram.fsm.context import FSMContext


async def email_otp_retry_after(
    container: Container, telegram_id: int, nickname: str
) -> int | None:
    """Reserve an email OTP attempt or return the time until retries are allowed."""
    user_key = f"rl:otp:{telegram_id}"
    if not await container.redis.set(user_key, 1, nx=True, ex=60):
        return max(1, await container.redis.ttl(user_key))

    nickname_key = f"rl:otp-nick:{nickname}"
    async with container.redis.pipeline() as pipeline:
        pipeline.incr(nickname_key)
        pipeline.expire(nickname_key, 3600, nx=True)
        count, _ = await pipeline.execute()
    if count > 5:
        return max(1, await container.redis.ttl(nickname_key))

    return None


def mass_invite_subject(telegram_id: int, token: str, nickname: str) -> str:
    """Bind the email challenge to the invite, Telegram account and student."""
    return f"mi:{telegram_id}:{token}:{nickname}"


def registration_subject(telegram_id: int, nickname: str) -> str:
    """Bind the registration challenge to the Telegram account and student."""
    return f"registration:{telegram_id}:{nickname}"


async def cancel_registration_email_otp(
    container: Container, state: FSMContext, telegram_id: int
) -> None:
    """Cancel the email challenge for the student selected in this flow."""
    student = await state.get_value("student")
    if not isinstance(student, dict) or not isinstance(student.get("login"), str):
        return
    nickname = student["login"]
    await container.verification_service.cancel(
        VerificationMethod.EMAIL_OTP, registration_subject(telegram_id, nickname)
    )
    user = await container.user_service.get_by_nickname(nickname)
    if user:
        await container.communities.log_student_event(
            user.id, "registration", "cancelled"
        )
