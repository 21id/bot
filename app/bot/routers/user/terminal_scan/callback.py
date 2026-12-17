from aiogram.filters.callback_data import CallbackData


class TerminalDecision(CallbackData, prefix="ts"):
    """Approve (a) or deny (d) a terminal sign-in: ts:{a|d}:{digest prefix}."""

    action: str
    handle: str
