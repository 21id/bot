from aiogram.filters.callback_data import CallbackData


class WebSignInAnswer(CallbackData, prefix="wsi"):
    """A pressed number of a portal sign-in request; 0 cancels it."""

    key: str
    pick: int


class WebSignInDeny(CallbackData, prefix="wsn"):
    """End a confirmed request and its sessions: "this was not me".

    `sure`: 0 asks for one confirmation, 1 does it, 2 keeps the sign-in.
    """

    key: str
    sure: int = 0
