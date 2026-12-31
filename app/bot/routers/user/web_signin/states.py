from aiogram.fsm.state import State, StatesGroup


class WebSignInStates(StatesGroup):
    """Waiting for the nickname of an account 21ID does not know."""

    nickname = State()
