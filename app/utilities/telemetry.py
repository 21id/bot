import re
from typing import Any
from uuid import uuid4

from sentry_sdk.types import Event, Hint

_EVENT_ID = re.compile(r"[0-9a-f]{32}\Z", re.ASCII)
_IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\Z", re.ASCII)
_MODULE = re.compile(r"app(?:\.[A-Za-z_][A-Za-z0-9_]*)*\Z", re.ASCII)
_FUNCTION = re.compile(
    r"(?:[A-Za-z_][A-Za-z0-9_]*\.)*(?:[A-Za-z_][A-Za-z0-9_]*|<module>)\Z", re.ASCII
)
_RELEASE = re.compile(r"(?:[0-9a-f]{7,40}|v?\d+\.\d+\.\d+(?:[-+]\d+)?)\Z", re.ASCII)


def _sanitize_frames(exception: dict[str, Any]) -> list[dict[str, Any]]:
    frames = []
    for frame in (exception.get("stacktrace") or {}).get("frames", []):
        module = frame.get("module")
        function = frame.get("function")
        lineno = frame.get("lineno")
        if (
            isinstance(module, str)
            and _MODULE.fullmatch(module)
            and isinstance(function, str)
            and _FUNCTION.fullmatch(function)
            and type(lineno) is int
            and lineno > 0
        ):
            frames.append({"module": module, "function": function, "lineno": lineno})
    return frames


def sanitize_event(event: Event, hint: Hint) -> Event | None:
    """Keep exception identities and application code locations, never payloads."""
    exceptions = []
    for exception in (event.get("exception") or {}).get("values", []):
        exception_type = exception.get("type")
        if not isinstance(exception_type, str) or not _IDENTIFIER.fullmatch(
            exception_type
        ):
            continue
        safe_exception: dict[str, Any] = {"type": exception_type}
        frames = _sanitize_frames(exception)
        if frames:
            safe_exception["stacktrace"] = {"frames": frames}
        exceptions.append(safe_exception)
    if not exceptions:
        return None

    event_id = event.get("event_id")
    if not isinstance(event_id, str) or not _EVENT_ID.fullmatch(event_id):
        event_id = uuid4().hex
    sanitized: Event = {
        "event_id": event_id,
        "exception": {"values": exceptions},
        "platform": "python",
    }
    level = event.get("level")
    if level in {"fatal", "error", "warning", "info", "debug"}:
        sanitized["level"] = level
    release = event.get("release")
    if isinstance(release, str) and _RELEASE.fullmatch(release):
        sanitized["release"] = release
    return sanitized
