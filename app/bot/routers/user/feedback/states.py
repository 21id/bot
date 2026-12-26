from aiogram.fsm.state import State, StatesGroup


class HelpStates(StatesGroup):
    """State for the Help form."""

    question = State()


class SuggestStates(StatesGroup):
    """States for suggesting a community."""

    title = State()
    link = State()
    note = State()


class FeedbackAdminStates(StatesGroup):
    """States for the administrator's answers."""

    help_reply = State()
    reject_reason = State()
