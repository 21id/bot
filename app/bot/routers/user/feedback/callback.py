from aiogram.filters.callback_data import CallbackData


class StartHelp(CallbackData, prefix="help"):
    """Open the Help form."""


class StartSuggest(CallbackData, prefix="sg_new"):
    """Start suggesting a community."""


class SkipNote(CallbackData, prefix="sg_skip"):
    """Send the suggestion without a note."""


class CancelFeedback(CallbackData, prefix="fb_cancel"):
    """Leave the Help or suggestion form."""


class HelpReply(CallbackData, prefix="help_reply"):
    """Answer a student's question."""

    user_id: int
    lang: str


class ReviewSuggestion(CallbackData, prefix="sg_review"):
    """Approve or reject a suggestion."""

    approve: bool
    id: str
