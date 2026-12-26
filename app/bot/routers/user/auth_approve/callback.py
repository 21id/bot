from aiogram.filters.callback_data import CallbackData


class AuthApprove(CallbackData, prefix="aa"):
    """Tap on a sign-in push: aa:{attempt}:{n|x|a|d}.

    A number, "Not me" (x), or the allow (a) / decline (d) answer after it.
    """

    attempt_id: str
    choice: str
