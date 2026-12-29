from typing import AsyncGenerator, Literal

from app.domain.chat.chat import INVITE_LINK, USERNAME_LINK, Chat
from app.domain.user.service import UserService
from app.infrastructure.mongodb.repositories.chat import ChatRepository


class ChatService:
    """Chats service."""

    def __init__(self, repo: ChatRepository | None, user_service: UserService) -> None:
        """Initialize Chat Service."""
        if repo is None:
            raise ValueError("Chat Repository is required")

        self.repo = repo
        self.user_service = user_service

    async def get_all(self, offset: int = 0, limit: int = 0) -> AsyncGenerator[Chat]:
        """Get all chats."""
        cursor = self.repo.get_all(offset, limit)

        async for document in cursor:
            if document:
                chat = Chat(**document)
                yield chat

    async def get_visible(
        self, user_id: str | None, everything: bool = False
    ) -> AsyncGenerator[Chat]:
        """Get public chats and the private ones the student belongs to."""
        cursor = await self.repo.get_visible(user_id, everything)

        async for document in cursor:
            if document:
                chat = Chat(**document)
                yield chat

    async def is_insider(self, chat: Chat, user_id: str | None) -> bool:
        """Check whether the student is a member or runs the community."""
        if user_id is None or chat.community_id is None:
            return False
        staff = [chat.owner_id, *chat.manager_ids, *chat.telegram_manager_ids]
        return user_id in map(str, staff) or await self.repo.is_member(
            chat.community_id, user_id
        )

    async def get_by_telegram_id(self, chat_id: int) -> Chat | None:
        """Get chat by its Telegram's chat id."""
        document = await self.repo.get_by_telegram_id(chat_id)

        chat = None
        if document:
            chat = Chat(**document)

        return chat

    async def get_by_community_id(self, community_id: str) -> Chat | None:
        """Get a community by its durable public ID."""
        document = await self.repo.get_by_community_id(community_id)
        return Chat(**document) if document else None

    async def register(
        self, telegram_id: int, title: str | None = None, *, configured: bool = True
    ) -> Chat:
        """Discover a chat or explicitly enable its configured behavior."""
        return Chat(**await self.repo.register(telegram_id, title, configured))

    async def remove(self, telegram_id: int, expected_id: str | None = None) -> bool:
        """Delete a chat and remove its ID from student profiles."""
        document = await self.repo.delete(telegram_id, expected_id)
        if document and document.get("community_id"):
            await self.user_service.remove_community_from_profiles(
                document["community_id"]
            )
        return document is not None

    async def add_member(self, chat: Chat, user_id: str) -> None:
        """Add a membership and discard it if the chat was removed concurrently."""
        community_id = chat.community_id
        if community_id is None:
            raise ValueError("Community UUID is required")

        await self.user_service.add_community(user_id, community_id)
        current = await self.get_by_telegram_id(chat.chat_id)
        if not current or current.community_id != community_id:
            await self.user_service.remove_community(user_id, community_id)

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

    async def set_telegram_link(
        self, chat_id: int, link: str
    ) -> Literal["set", "invalid", "private"]:
        """Set the Telegram link; an invite is refused for a public community."""
        invite = bool(INVITE_LINK.fullmatch(link))
        if not invite and not USERNAME_LINK.fullmatch(link):
            return "invalid"
        stored = await self.repo.set_telegram_link(chat_id, link, invite)
        return "set" if stored else "private"
