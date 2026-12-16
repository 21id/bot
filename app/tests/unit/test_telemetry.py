import json
import re
from typing import Any, cast

from app.utilities.telemetry import sanitize_event

import pytest
import sentry_sdk
from sentry_sdk.envelope import Envelope
from sentry_sdk.transport import Transport
from sentry_sdk.types import Event

SECRET = "private@example.com token=secret otp=123456 telegram_id=987654"
EVENT_ID = "0123456789abcdef0123456789abcdef"


class RecordingTransport(Transport):
    def __init__(self) -> None:
        super().__init__()
        self.envelopes: list[Envelope] = []

    def capture_envelope(self, envelope: Envelope) -> None:
        self.envelopes.append(envelope)


def test_exception_event_keeps_only_code_identity() -> None:
    event: dict[str, Any] = {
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
        "event_id": EVENT_ID,
        "timestamp": SECRET,
        "level": "error",
        "platform": "python",
        "release": "1.2.3",
    }

    sanitized = sanitize_event(
        cast(Event, event), {"original_exception": ValueError(SECRET)}
    )

    assert sanitized == {
        "event_id": EVENT_ID,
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
def test_non_exception_and_unsafe_exception_events_are_dropped(
    event: dict[str, Any],
) -> None:
    assert sanitize_event(cast(Event, event), {}) is None


def test_untrusted_metadata_and_frame_identifiers_are_removed() -> None:
    event: dict[str, Any] = {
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
        "event_id": EVENT_ID,
    }

    assert sanitize_event(cast(Event, event), {}) == {
        "event_id": EVENT_ID,
        "exception": {"values": [{"type": "RuntimeError"}]},
        "platform": "python",
    }


@pytest.mark.parametrize(
    "event_id",
    [None, "", SECRET, "A" * 32, "a" * 31, "a" * 33, 123, ["a" * 32]],
)
def test_missing_or_invalid_event_ids_are_replaced(event_id: object) -> None:
    event: dict[str, Any] = {"exception": {"values": [{"type": "RuntimeError"}]}}
    if event_id is not None:
        event["event_id"] = event_id

    sanitized = sanitize_event(cast(Event, event), {})

    assert sanitized is not None
    generated_id = sanitized["event_id"]
    assert re.fullmatch(r"[0-9a-f]{32}", generated_id)
    assert sanitized == {
        "event_id": generated_id,
        "exception": {"values": [{"type": "RuntimeError"}]},
        "platform": "python",
    }


def test_sdk_capture_delivers_sanitized_exception_envelope() -> None:
    transport = RecordingTransport()
    with (
        sentry_sdk.new_scope() as scope,
        sentry_sdk.Client(
            dsn="https://public@example.invalid/1",
            transport=transport,
            default_integrations=False,
            auto_enabling_integrations=False,
            before_send=sanitize_event,
        ) as client,
    ):
        scope.set_client(client)
        scope.set_user({"email": "private@example.com"})
        scope.set_extra("payload", SECRET)
        scope.set_tag("identity", SECRET)
        scope.add_breadcrumb(message=SECRET)
        try:
            raise RuntimeError(SECRET)
        except RuntimeError as error:
            event_id = scope.capture_exception(error)
        client.flush()

    assert event_id is not None
    assert re.fullmatch(r"[0-9a-f]{32}", event_id)
    assert len(transport.envelopes) == 1
    envelope = transport.envelopes[0]
    event = envelope.get_event()
    assert event is not None
    assert event["event_id"] == event_id
    assert envelope.headers["event_id"] == event_id
    assert event["exception"]["values"][0]["type"] == "RuntimeError"
    assert set(event) <= {"event_id", "exception", "platform", "level", "release"}
    payload = envelope.serialize()
    for secret in SECRET.split():
        assert secret.encode() not in payload
    assert b'"value"' not in payload
    assert b'"vars"' not in payload
