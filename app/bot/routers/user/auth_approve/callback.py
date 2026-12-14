from aiogram.filters.callback_data import CallbackData


class AuthApprove(CallbackData, prefix="aa"):
    """Number tap (digits) or "Not me" (x) on a sign-in push: aa:{attempt}:{n|x}."""

    attempt_id: str
    choice: str
