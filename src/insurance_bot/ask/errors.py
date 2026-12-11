"""Failures of the ask command, labelled by the stage that failed."""

from insurance_bot.llm import CallLimitError


class AskError(Exception):
    """A stage failed, so no answer can be given.

    This is different from insufficient evidence, which is a normal result.

    Attributes:
        stage: One of the stage names below, e.g. ``DATABASE``.
        message: What happened and how to fix it.
    """

    DATABASE = "Database"
    EMBEDDING = "Embedding"
    REWRITE = "Query rewrite"
    API = "Claude API"
    VALIDATION = "Answer validation"

    def __init__(self, stage: str, message: str):
        super().__init__(f"{stage} error: {message}")
        self.stage = stage
        self.message = message


def describe_api_error(error: BaseException) -> str:
    """Explains a failed Claude call without needing the SDK installed.

    Args:
        error: The exception raised by the Anthropic SDK.

    Returns:
        A short explanation with a fix where one is known. The raw error is
        included only when nothing more specific is known. Redact it before
        printing.
    """
    if isinstance(error, CallLimitError):
        return str(error)
    status = getattr(error, "status_code", None)
    name = type(error).__name__
    if status in (401, 403) or "authentication method" in str(error):
        return ("Claude did not accept the credentials. Run ant auth login, or set "
                "ANTHROPIC_API_KEY in .env.")
    if status == 404:
        return "Claude does not know this model ID. Check --answer-model and --rewrite-model."
    if status == 429:
        return "Claude's rate limit was reached. Wait a moment and try again."
    if status is not None and status >= 500:
        return f"Claude is temporarily unavailable (HTTP {status}). Try again later."
    if name in ("APIConnectionError", "APITimeoutError"):
        return f"Could not reach Claude ({name}). Check your internet connection."
    return f"{name}: {str(error)[:300]}"
