"""The ask pipeline: search query, retrieval, grounded answer.

Dependencies are passed in as functions, so tests need no database, model or API.
"""

from collections.abc import Callable
from dataclasses import dataclass, field

from insurance_bot.ask.answer import (
    Answerer,
    CitedStatement,
    Passage,
    number_passages,
    resolve_citations,
)

TOP_K = 5

# (query, insurer_id, limit) -> rows as returned by vector_search, best first
Searcher = Callable[[str, str, int], list[dict]]


@dataclass(frozen=True)
class AskResult:
    """What the pipeline found.

    Attributes:
        search_query: The text that was searched (the German rewrite for English).
        passages: Everything that was retrieved, best first.
        statements: The cited answer; empty means insufficient evidence.
        unresolved: What the evidence leaves open, or an empty string.
    """

    search_query: str
    passages: list[Passage] = field(default_factory=list)
    statements: list[CitedStatement] = field(default_factory=list)
    unresolved: str = ""


def answer_question(question: str, insurer_id: str, language: str, *,
                    rewrite: Callable[[str], str], search: Searcher, answer: Answerer) -> AskResult:
    """Answers one question from one insurer's passages.

    Args:
        question: The user's original question.
        insurer_id: The only insurer to search.
        language: ``"en"`` or ``"de"``; also the answer language.
        rewrite: English question to German search query. Used only for English.
        search: Insurer-scoped passage search.
        answer: Calls the model. Not called when nothing was retrieved.

    Returns:
        The result, with no statements when the evidence is insufficient.

    Raises:
        AskError: If a stage fails or the model's citations are invalid.
    """
    query = rewrite(question) if language == "en" else question
    passages = number_passages(search(query, insurer_id, TOP_K))
    if not passages:
        return AskResult(query)
    grounded = answer(question, language, passages)
    return AskResult(query, passages, resolve_citations(grounded, passages), grounded.unresolved)
