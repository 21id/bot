import json

from app.utilities.telemetry import sanitize_event

import pytest

SECRET = "private@example.com token=secret otp=123456 telegram_id=987654"


def test_exception_event_keeps_only_code_identity() -> None:
    event = {
        "exception": {
            "values": [
                {
                    "type": "ValueError",
                    "value": SECRET,
                    "module": SECRET,
                    "mechanism": {"data": SECRET},
                    "stacktrace": {
                        "frames": [
                            {
                                "module": "app.bot.handlers",
                                "function": "Handler.handle",
                                "lineno": 42,
                                "filename": SECRET,
                                "abs_path": SECRET,
                                "context_line": SECRET,
                                "pre_context": [SECRET],
                                "post_context": [SECRET],
                                "vars": {"token": SECRET},
                            },
                            {
                                "module": "third_party.client",
                                "function": "send",
                                "lineno": 15,
                                "vars": {"password": SECRET},
                            },
                        ]
                    },
                }
            ]
        },
        "request": {"headers": {"Authorization": SECRET}, "data": SECRET},
        "user": {"email": SECRET},
        "extra": {"payload": SECRET},
        "contexts": {"telegram": SECRET},
        "headers": {"Authorization": SECRET},
        "breadcrumbs": {"values": [{"message": SECRET}]},
        "message": SECRET,
        "logentry": {"message": SECRET, "params": [SECRET]},
        "tags": {"identity": SECRET},
        "transaction": SECRET,
        "server_name": SECRET,
        "environment": SECRET,
        "unknown_future_sdk_field": SECRET,
        "level": "error",
        "platform": "python",
        "release": "1.2.3",
    }

    sanitized = sanitize_event(event, {"original_exception": ValueError(SECRET)})

    assert sanitized == {
        "exception": {
            "values": [
                {
                    "type": "ValueError",
                    "stacktrace": {
                        "frames": [
                            {
                                "module": "app.bot.handlers",
                                "function": "Handler.handle",
                                "lineno": 42,
                            }
                        ]
                    },
                }
            ]
        },
        "platform": "python",
        "level": "error",
        "release": "1.2.3",
    }
    assert SECRET not in json.dumps(sanitized)
    assert event["exception"]["values"][0]["value"] == SECRET


@pytest.mark.parametrize(
    "event",
    [
        {"message": SECRET},
        {"logentry": {"message": SECRET}},
        {"exception": {"values": []}, "extra": {"secret": SECRET}},
        {"exception": {"values": [{"type": SECRET, "value": SECRET}]}},
    ],
)
def test_non_exception_and_unsafe_exception_events_are_dropped(event: dict) -> None:
    assert sanitize_event(event, {}) is None


def test_untrusted_metadata_and_frame_identifiers_are_removed() -> None:
    event = {
        "exception": {
            "values": [
                {
                    "type": "RuntimeError",
                    "value": SECRET,
                    "stacktrace": {
                        "frames": [
                            {"module": SECRET, "function": "handle", "lineno": 1},
                            {"module": "app.bot", "function": SECRET, "lineno": 1},
                            {
                                "module": "app.bot",
                                "function": "handle",
                                "lineno": SECRET,
                            },
                        ]
                    },
                }
            ]
        },
        "level": SECRET,
        "platform": SECRET,
        "release": SECRET,
    }

    assert sanitize_event(event, {}) == {
        "exception": {"values": [{"type": "RuntimeError"}]},
        "platform": "python",
    }
