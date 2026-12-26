class BaseError(Exception):
    """Base error."""

    message: str = "Unknown error"

    def __init__(  # noqa: B042
        self,
        *,
        client_message: dict | str | None = None,
        support_details: dict | str | None = None,
        notify_user: bool = True,
    ) -> None:
        """Base error initialization."""
        # Text for user
        self.client_message = client_message or (
            "No additional information provided. " "Use /help to reach us."
        )
        # Text for admin
        self.support_details = support_details or self.message
        # Setting if user should be notified, or only admin
        self.notify_user = notify_user

        super().__init__(self.message)
