"""Rewrites an English question into one German search query with Claude.

Used by the retrieval benchmark's ``en_rewrite_de_vector`` method. The rewriter
sees only the English question: no German reference question, no expected
passage and no search results.

Needs the optional ``llm`` extra (``pip install -e ".[llm]"``) and Anthropic
credentials: ``ant auth login`` or ``ANTHROPIC_API_KEY`` in ``.env``.
"""

from collections.abc import Callable

DEFAULT_REWRITE_MODEL = "claude-haiku-5-5"

# Generic instructions only. Nothing from the benchmark goes in here.
REWRITE_INSTRUCTIONS = (
    "You turn an English question about German statutory health or long-term care "
    "insurance into one natural German search query for a German insurer's website. "
    "Preserve the original intent. Do not answer the question and do not add facts. "
    "Return only the German query: no quotes, no explanation."
)

Rewriter = Callable[[str], str]


def rewrite_request(question: str, model: str, instructions: str = REWRITE_INSTRUCTIONS,
                    schema: dict | None = None) -> dict:
    """Builds the Messages API request for one rewrite.

    Args:
        question: The question, exactly as the user asked it.
        model: Claude model ID.
        instructions: The system prompt.
        schema: JSON schema the output must follow, or None for plain text.

    Returns:
        Keyword arguments for ``client.messages.create``. The only user content
        is the question.
    """
    output_config = {"effort": "low"}
    if schema:
        output_config["format"] = {"type": "json_schema", "schema": schema}
    return {
        "model": model,
        "max_tokens": 1024,
        "system": instructions,
        "output_config": output_config,
        "messages": [{"role": "user", "content": question}],
    }


def clean_rewrite(text: str) -> str:
    """Keeps only the query: first non-empty line, without surrounding quotes.

    Args:
        text: The model's text output.

    Returns:
        The German query.

    Raises:
        ValueError: If nothing is left.
    """
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    query = lines[0].strip("\"'„“”«» ") if lines else ""
    if not query:
        raise ValueError("The rewriter returned an empty query.")
    return query


def make_claude_rewriter(model: str = DEFAULT_REWRITE_MODEL, client=None, *,
                         instructions: str = REWRITE_INSTRUCTIONS, schema: dict | None = None,
                         clean=clean_rewrite) -> Callable:
    """Creates a rewriter that calls Claude once per question.

    Args:
        model: Claude model ID (default: Haiku, the cheapest).
        client: An ``anthropic.Anthropic`` client; tests pass a fake.
        instructions: The system prompt.
        schema: JSON schema the output must follow, or None for plain text.
        clean: Turns the model's text into the result.

    Returns:
        A function from question to whatever ``clean`` returns, by default one
        German query.

    Raises:
        RuntimeError: If the ``anthropic`` package is missing, or (when called)
            if the API call fails. The message says how to fix it.
    """
    if client is None:
        try:
            import anthropic
        except ImportError as error:
            raise RuntimeError(
                'The anthropic package is not installed. Run: pip install -e ".[llm]"  '
                "(or skip this method with --skip-rewrite)"
            ) from error
        client = anthropic.Anthropic()

    def rewrite(question: str):
        try:
            response = client.messages.create(**rewrite_request(question, model, instructions,
                                                                schema))
        except Exception as error:  # anthropic.APIError and friends; keep the message.
            raise RuntimeError(
                f"Rewriting with {model} failed: {error}. Check your credentials "
                "(ant auth login, or ANTHROPIC_API_KEY in .env)."
            ) from error
        if response.stop_reason not in ("end_turn", "stop_sequence"):
            raise RuntimeError(f"Rewriting with {model} stopped early ({response.stop_reason}).")
        text = "".join(block.text for block in response.content if block.type == "text")
        return clean(text)

    return rewrite
