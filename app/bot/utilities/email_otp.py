from app.bootstrap import Container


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
