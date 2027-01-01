from app.domain.community.suggestions import DAILY_LIMIT, Suggestions

from bson import ObjectId


async def test_duplicates_limit_and_single_result(migrated_mongo):
    suggestions = Suggestions(migrated_mongo.db)
    author = str(ObjectId())
    row = await suggestions.add(author, "Club", "https://t.me/club_name", "")

    assert await suggestions.duplicate("https://t.me/club_name")
    assert not await suggestions.duplicate("https://t.me/other_name")

    assert await suggestions.decide(row["_id"], "rejected", None, "Not a club")
    assert not await suggestions.decide(row["_id"], "approved", None)
    assert not await suggestions.duplicate("https://t.me/club_name")
    assert (await suggestions.claim_result(row["_id"]))["reason"] == "Not a club"
    assert await suggestions.claim_result() is None

    for number in range(DAILY_LIMIT - 1):
        assert not await suggestions.limit_reached(author)
        await suggestions.add(author, "Club", f"https://t.me/club_{number}", "")
    assert await suggestions.limit_reached(author)
