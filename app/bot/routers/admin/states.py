from aiogram.fsm.state import State, StatesGroup


class AdminChatStates(StatesGroup):
    """State for selecting a group to add to 21ID."""

    selecting = State()
