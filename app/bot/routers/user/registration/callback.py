import sentry_sdk

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError
from aiogram.filters.callback_data import CallbackData


class GetDetails(CallbackData, prefix="welcome_details"):
    """CallbackData object for getting welcome details from menu."""

    pass


class RegistrationMenu(CallbackData, prefix="welcome_main"):
    """CallbackData object for returning back to registration menu."""

    pass


class StartRegistration(CallbackData, prefix="welcome_reg_start"):
    """CallbackData object for starting registration."""

    # Params for join request
    approve_join: bool = False
    join_chat_id: int = 0
    # Only buttons already sent carry it: a title can exceed Telegram's 64 bytes
    join_chat_title: str = ""

    async def chat_title(self, bot: Bot) -> str:
        """Return the title of the chat being joined."""
        if self.join_chat_title:
            return self.join_chat_title
        try:
            return (await bot.get_chat(self.join_chat_id)).title or ""
        except TelegramAPIError as e:
            sentry_sdk.capture_exception(e)
            return ""


class ChangeNickname(CallbackData, prefix="welcome_reg_change_nickname"):
    """CallbackData object for changing nickname."""

    pass


class SendMigrationOtpEmail(CallbackData, prefix="migration_otp_email"):
    """CallbackData object for sending migration OTP via email."""

    pass
