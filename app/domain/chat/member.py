from typing import Optional

from app.domain.utils.omit import BaseModel_


class ChatMember(BaseModel_):
    """Telegram chat member tracked by the bot."""

    chat_id: int
    user_id: int
    username: Optional[str] = None
    full_name: Optional[str] = None
