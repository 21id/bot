"""Consumer of the `student_sync_jobs` queue filled by the web admin."""

import asyncio
from datetime import UTC, datetime, timedelta

import sentry_sdk

from app.bootstrap import Container
from app.domain.user.sync import SyncError

from pymongo import ReturnDocument

STUCK_AFTER = timedelta(minutes=5)


async def process_next(container: Container) -> bool:
    """Claim and run one job; False when the queue is empty."""
    jobs = container.mongo.db["student_sync_jobs"]
    now = datetime.now(UTC)
    job = await jobs.find_one_and_update(
        {
            "$or": [
                {"status": "pending"},
                {"status": "processing", "started_at": {"$lt": now - STUCK_AFTER}},
            ]
        },
        {"$set": {"status": "processing", "started_at": now}},
        sort=[("created_at", 1)],
        return_document=ReturnDocument.AFTER,
    )
    if job is None:
        return False

    result: dict[str, object] = {"status": "done", "error_code": None}
    try:
        user = await container.user_service.get_by_id(str(job["user_id"]))
        if user is None:
            raise SyncError("user_not_found")
        _, result["before"], result["after"] = await container.student_sync.sync(user)
    except SyncError as e:
        result = {"status": "failed", "error_code": e.code}
    except Exception as e:
        sentry_sdk.capture_exception(e)
        result = {"status": "failed", "error_code": "processing_failed"}

    result["finished_at"] = datetime.now(UTC)
    # `started_at` is the claim: a worker that lost the job cannot overwrite it
    await jobs.update_one(
        {"_id": job["_id"], "status": "processing", "started_at": job["started_at"]},
        {"$set": result},
    )
    return True


async def run(container: Container) -> None:
    """Process refresh jobs until cancelled."""
    while True:
        try:
            if await process_next(container):
                await asyncio.sleep(1)
                continue
        except Exception as e:
            sentry_sdk.capture_exception(e)
        await asyncio.sleep(3)
