"""The ask pipeline: search query, retrieval, grounded answer.

Dependencies are passed in as functions, so tests need no database, model or API.
"""

from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field

from insurance_bot.ask.answer import (
    Answerer,
    CitedStatement,
    Passage,
    Status,
    number_passages,
    resolve_citations,
)
from insurance_bot.ask.queries import drop_names, merge_results
from insurance_bot.insurers import INSURERS

TOP_K = 12
# A page found this often is probably the right one, so its other sections are read too.
EXPAND_HITS, EXPAND_PAGES = 3, 2

# (query, insurer_id, limit) -> rows as returned by hybrid_search, best first
Searcher = Callable[[str, str, int], list[dict]]
# (final URLs, insurer_id) -> every passage of these pages, in page order
PageReader = Callable[[list[str], str], list[dict]]


@dataclass(frozen=True)
class AskResult:
    """What the pipeline found.

    Attributes:
        search_query: The German texts that were searched, separated by " | ".
        passages: Everything that was retrieved, best first.
        statements: The cited answer; empty means insufficient evidence, unless
            there is a follow-up question.
        unresolved: What the evidence leaves open, or an empty string.
        status: The outcome the model reported.
        follow_up: A question to the member, or an empty string.
    """

    search_query: str
    passages: list[Passage] = field(default_factory=list)
    statements: list[CitedStatement] = field(default_factory=list)
    unresolved: str = ""
    status: Status = "insufficient_evidence"
    follow_up: str = ""


def remaining_sections(rows: list[dict], insurer_id: str, read_pages: PageReader) -> list[dict]:
    """Reads the sections of well-matching pages that the search did not return.

    A page often spreads one answer over sections, e.g. how long and how much.

    Args:
        rows: The search results.
        insurer_id: The insurer.
        read_pages: Reads every passage of some pages.

    Returns:
        The other passages of the pages found at least ``EXPAND_HITS`` times,
        at most ``EXPAND_PAGES`` pages.
    """
    pages = Counter(row["final_url"] for row in rows).most_common(EXPAND_PAGES)
    urls = [url for url, hits in pages if hits >= EXPAND_HITS]
    known = {row["chunk_id"] for row in rows}
    return [row for row in read_pages(urls, insurer_id) if row["chunk_id"] not in known] if urls else []


def answer_question(question: str, insurer_id: str, language: str, *,
                    rewrite: Callable[[str], list[str]], search: Searcher, answer: Answerer,
                    read_pages: PageReader = lambda urls, insurer_id: []) -> AskResult:
    """Answers one question from one insurer's passages.

    Args:
        question: The user's original question.
        insurer_id: The only insurer to search.
        language: ``"en"`` or ``"de"``; also the answer language.
        rewrite: Question to German search queries (``ask/queries.py``).
        search: Insurer-scoped passage search.
        answer: Calls the model. Not called when nothing was retrieved.
        read_pages: Reads the remaining sections of the pages found most often.

    Returns:
        The result, with no statements when the evidence is insufficient.

    Raises:
        AskError: If a stage fails or the model's citations are invalid.
    """
    names = INSURERS[insurer_id].names if insurer_id in INSURERS else ()
    queries = rewrite(question)
    if language == "de" and len(queries) <= 2:  # one question: the member's own wording is safest
        queries = [question, *queries[1:]]
    queries = [drop_names(query, names) for query in queries]
    query = " | ".join(queries)
    results = [search(q, insurer_id, TOP_K) for q in queries]
    rows = merge_results(results, TOP_K)
    rows += remaining_sections(rows, insurer_id, read_pages)
    passages = number_passages(rows)
    if not passages:
        return AskResult(query)
    grounded = answer(question, language, passages)
    follow_up = grounded.follow_up if grounded.status == "needs_clarification" else ""
    return AskResult(query, passages, resolve_citations(grounded, passages), grounded.unresolved,
                     grounded.status, follow_up)
