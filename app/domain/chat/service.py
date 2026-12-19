from typing import AsyncGenerator

from app.domain.chat.chat import Chat
from app.domain.chat.member import ChatMember
from app.infrastructure.mongodb.repositories.chat import ChatRepository


class ChatService:
    """Chats service."""

    def __init__(self, repo: ChatRepository | None) -> None:
        """Initialize Chat Service."""
        # Params check
        if not all([repo]):
            raise ValueError("Chat Repository is required")

        self.repo = repo

    async def get_all(self) -> AsyncGenerator[Chat]:
        """Get all chats."""
        cursor = self.repo.get_all()

        async for document in cursor:
            if document:
                chat = Chat(**document)
                yield chat

    async def get_all_public(self) -> AsyncGenerator[Chat]:
        """Get all chats."""
        cursor = self.repo.get_all_public()

        async for document in cursor:
            if document:
                chat = Chat(**document)
                yield chat

    async def get_by_telegram_id(self, chat_id: int) -> Chat | None:
        """Get chat by its Telegram's chat id."""
        document = await self.repo.get_by_telegram_id(chat_id)

        chat = None
        if document:
            chat = Chat(**document)

        return chat

    async def upsert(self, chat: Chat) -> None:
        """Get chat by its Telegram's chat id."""
        chat_data = chat.model_dump()

        await self.repo.upsert(chat_data, chat.chat_id)

    async def update_topic_id(self, chat_id: int, topic_id: int) -> bool:
        """Update topic id of a chat."""
        res = await self.repo.update(
            chat_id, update={"$set": {"id_topic_id": topic_id}}
        )

        if res.modified_count == 1:
            return True
        return False

    async def set_allow_intensive(self, chat_id: int, result: bool) -> bool:
        """Setting if chat may allow intensive students."""
        res = await self.repo.update(
            chat_id, update={"$set": {"intensive_allowed": result}}
        )

        if res.modified_count == 1:
            return True
        return False

    async def set_allow_core(self, chat_id: int, result: bool) -> bool:
        """Setting if chat may allow core education students."""
        res = await self.repo.update(chat_id, update={"$set": {"core_allowed": result}})

        if res.modified_count == 1:
            return True
        return False

    async def set_join_desc(self, chat_id: int, text: str | None = None) -> bool:
        """Setting description of a chat, which is sent on user join."""
        res = await self.repo.update(chat_id, update={"$set": {"desc_on_join": text}})

        if res.modified_count == 1:
            return True
        return False

    async def set_desc(self, chat_id: int, text: str | None = None) -> bool:
        """Setting description of a chat."""
        res = await self.repo.update(chat_id, update={"$set": {"description": text}})

        if res.modified_count == 1:
            return True
        return False

    async def set_title(self, chat_id: int, text: str | None = None) -> bool:
        """Setting title of a chat."""
        res = await self.repo.update(chat_id, update={"$set": {"title": text}})

        if res.modified_count == 1:
            return True
        return False

    async def set_join_link(self, chat_id: int, link: str) -> bool:
        """Setting join link."""
        res = await self.repo.update(chat_id, update={"$set": {"join_link": link}})

        if res.modified_count == 1:
            return True
        return False

    async def set_tribe(self, chat_id: int, tribe: str | None = None) -> bool:
        """Setting tribe (coalition) restriction of a chat."""
        res = await self.repo.update(chat_id, update={"$set": {"tribe": tribe}})

        if res.modified_count == 1:
            return True
        return False

    async def track_member(
        self,
        chat_id: int,
        user_id: int,
        username: str | None = None,
        full_name: str | None = None,
    ) -> None:
        """Remember a chat member seen by the bot."""
        await self.repo.upsert_member(chat_id, user_id, username, full_name)

    async def untrack_member(self, chat_id: int, user_id: int) -> None:
        """Forget a chat member who left the chat."""
        await self.repo.remove_member(chat_id, user_id)

    async def get_members(self, chat_id: int) -> list[ChatMember]:
        """Get tracked members of a chat."""
        cursor = self.repo.get_members(chat_id)
        members: list[ChatMember] = []
        async for document in cursor:
            if document:
                members.append(ChatMember(**document))
        return members
