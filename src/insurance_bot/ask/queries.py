"""Turns a member's question into German search queries.

Members use everyday words ("Zahnspange", "braces") where the insurer's pages use
official terms ("Kieferorthopädie"). So each question is searched as a question, or as
two if it asks two things, and once more with official keywords.
"""

import re
from collections.abc import Sequence

from pydantic import BaseModel, ConfigDict, ValidationError

from insurance_bot.index.hybrid import body_text

# Generic instructions only: nothing from the evaluation cases goes in here.
QUERY_INSTRUCTIONS = """\
You prepare a website search for a member of a German statutory health insurer. The member's \
question is in English or German. Write the search queries in German.
"questions": the question as the member would ask it in everyday German, keeping details such as \
age, care level or amounts. Give one, or two complete ones if the member asks two different \
things, such as how long and how much.
"keywords": two to four words naming the topic in the official terms such websites use, which may \
differ from the member's everyday words.
Leave out the insurer's name and general words such as Krankenkasse, Krankenversicherung or \
Leistung, which match every page. Preserve the original intent. Do not answer the question and do \
not add facts, such as an age or a group the member did not mention.\
"""


class SearchQueries(BaseModel):
    """The structured output of the query writer.

    Attributes:
        questions: One or two German questions.
        keywords: Official German terms for the topic.
    """

    model_config = ConfigDict(extra="forbid")

    questions: list[str]
    keywords: str


def clean_queries(text: str) -> list[str]:
    """Reads the model's JSON.

    Args:
        text: The model's text output.

    Returns:
        Up to two German questions, then the keywords.

    Raises:
        ValueError: If the output doesn't match the format or is empty.
    """
    try:
        parsed = SearchQueries.model_validate_json(text)
    except ValidationError as error:
        raise ValueError("The rewriter's output did not match the expected format. Try again.") from error
    queries = [" ".join(q.split()) for q in [*parsed.questions[:2], parsed.keywords]]
    queries = [q for q in queries if q]
    if not queries:
        raise ValueError("The rewriter returned an empty query.")
    return queries


def drop_names(query: str, names: Sequence[str]) -> str:
    """Removes the insurer's name, which matches every page and hides the topic.

    Args:
        query: A search query.
        names: The insurer's names, longest first. Compounds such as "TK-App" stay.

    Returns:
        The query without the names, or unchanged if nothing else is left.
    """
    pattern = "|".join(map(re.escape, names))
    if not pattern:
        return query
    shorter = re.sub(rf"\(?\b(?:(?:die|der|bei der|von der)\s+)?(?:{pattern})\b(?![-\w])\)?", "", query,
                     flags=re.IGNORECASE)
    shorter = " ".join(shorter.split())
    return shorter if re.search(r"\w", shorter) else query


def merge_results(results: Sequence[Sequence[dict]], limit: int) -> list[dict]:
    """Takes turns between result lists: each list's best row, then each second best.

    Every query keeps its best rows this way. Adding scores up instead would favor
    rows that are mediocre for all queries.

    Args:
        results: One list of rows per query, best first.
        limit: Maximum number of rows.

    Returns:
        Rows without repeats: no passage twice, and no two with the same text.
    """
    merged, seen = [], set()
    for position in range(max(map(len, results), default=0)):
        for rows in results:
            if position >= len(rows):
                continue
            row = rows[position]
            keys = {row["chunk_id"], body_text(row["text"])}
            if not keys & seen:
                merged.append(row)
                seen |= keys
    return merged[:limit]
