from unittest.mock import AsyncMock, MagicMock

from app.bot.routers.chat.community.join_links import allows_link, matches_rules
from app.domain.chat.chat import Chat
from app.domain.user.user import User

import pytest
from bson import ObjectId
from pydantic import ValidationError

STAFF_DOCUMENT = {
    "_id": ObjectId(),
    "account_type": "adm",
    "nickname": "adm_anna",
    "name": "Anna",
    "campus": None,
    "created_by": ObjectId(),
    "is_verified": True,
    "verifications": [],
}
STUDENT_DOCUMENT = {
    "_id": ObjectId(),
    "nickname": "jdoe",
    "campus": {"uuid": "c-uuid", "short_name": "TAS"},
    "wave_name": "24_03_TAS",
    "parallel": "Core program",
    "is_verified": True,
}


def test_staff_document_loads_without_school_data():
    user = User(**STAFF_DOCUMENT)
    assert user.is_staff and user.nickname == "adm_anna"
    assert user.campus is None and user.wave_name is None and user.parallel is None


def test_student_document_is_unchanged():
    user = User(**STUDENT_DOCUMENT)
    stored = user.model_dump()
    assert not user.is_staff
    assert "account_type" not in stored
    assert stored["campus"]["short_name"] == "TAS"
    assert stored["wave_name"] == "24_03_TAS"


@pytest.mark.parametrize("missing", [{"campus": None}, {}])
def test_student_still_needs_a_campus(missing):
    document = {k: v for k, v in STUDENT_DOCUMENT.items() if k != "campus"} | missing
    with pytest.raises(ValidationError, match="campus"):
        User(**document)


@pytest.mark.parametrize(
    "rules",
    [{"campuses": ["TAS", "None"]}, {"waves": ["None"]}, {"education": ["intensive"]}],
)
def test_school_criteria_never_admit_staff(rules):
    assert not matches_rules(rules, User(**STAFF_DOCUMENT))


def test_named_staff_are_admitted():
    assert matches_rules({"nicknames": ["adm_anna"]}, User(**STAFF_DOCUMENT))


async def test_tribe_link_denies_staff():
    links = AsyncMock()
    links.find_one.return_value = {"enabled": True, "rules": {"tribes": ["7"]}}
    container = MagicMock()
    container.mongo.db = {"web_community_join_links": links}
    chat = Chat(chat_id=-1, community_id="community")
    assert not await allows_link(container, chat, User(**STAFF_DOCUMENT), "exact")


async def test_core_only_chat_does_not_admit_staff():
    collection = AsyncMock()
    collection.find_one.return_value = None
    container = MagicMock()
    container.mongo.db = {"web_community_join_links": collection, "chat": collection}
    chat = Chat(chat_id=-1, community_id="community", core_allowed=True)
    assert not await allows_link(container, chat, User(**STAFF_DOCUMENT), None)
    assert await allows_link(container, chat, User(**STUDENT_DOCUMENT), None)
