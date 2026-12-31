from datetime import UTC, datetime, timedelta

from app.bootstrap import Container

from aiogram import Bot
from aiogram.exceptions import TelegramForbiddenError

# What the web API may have taken back, in the order shown
UNDONE = (
    "sessions",
    "telegram",
    "passkey",
    "face",
    "keys",
    "deletion",
    "handover",
    "deletion_started",
    "handover_accepted",
)


async def report_undone(container: Container, bot: Bot) -> None:
    """Tell the student what was undone, once all of it is.

    Somebody who could end only one session is told nothing about the account.
    """
    rows = container.web_signins.revocations
    now = datetime.now(UTC)
    job = await rows.find_one_and_update(
        {"status": "done", "next_attempt_at": {"$lte": now}},
        {"$set": {"next_attempt_at": now + timedelta(minutes=1)}},
    )
    if not job:
        return
    if not job["full"]:
        await rows.delete_one({"_id": job["_id"]})
        return
    i18n = container.i18n_core.get_context(job["language"])
    lines = [
        f"• {i18n.get(f'web-undone-{code}')}"
        for code in UNDONE
        if code in job["changes"]
    ]
    if "deletion_started" in job["changes"]:
        # The account is going: nothing was put back, so nothing says "done"
        text = i18n.get("web-undone-deletion_started")
    else:
        text = i18n.get("web-signin-undone", changes="\n".join(lines))
    try:
        await bot.send_message(job["telegram_id"], text, parse_mode=None)
    except TelegramForbiddenError:
        pass
    await rows.delete_one({"_id": job["_id"]})
