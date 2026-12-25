from aiogram.fsm.state import State, StatesGroup


class CommunityStates(StatesGroup):
    """State for searching communities."""

    search = State()
