"""Every action the portal can ask to confirm has words in every language."""

import json
from pathlib import Path

LOCALES = Path(__file__).parents[2] / "bot" / "locales"
ACTIONS = (
    "account",
    "account-deletion",
    "broadcast",
    "card-export",
    "card-keys",
    "data-export",
    "keys",
    "security-key",
    "special-access",
    "end-sessions",
    "secrets",
    "face-setup",
    "face-signin",
)


def test_every_action_is_named_and_the_message_shows_where_and_when() -> None:
    for path in LOCALES.glob("*.json"):
        texts = json.loads(path.read_text())
        assert all(texts[f"auth-action-{name}"] for name in ACTIONS), path.name
        for field in ("{action}", "{device}", "{place}", "{time}"):
            assert field in texts["auth-confirm-text"], path.name
        # The technical name of an action never reaches the student
        for end in ("answered", "rejected", "expired"):
            assert "{action}" in texts[f"auth-confirm-{end}"], path.name
            assert "{client_name}" not in texts[f"auth-confirm-{end}"], path.name
