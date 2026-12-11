"""Hybrid search: keyword and vector rankings combined.

Vector search finds passages with a similar meaning, keyword search finds exact
terms such as "Zahnreinigung". Reciprocal rank fusion (RRF) combines the two using
only the positions, because their scores are on different scales.
"""

from collections.abc import Sequence

import psycopg
from psycopg.rows import dict_row

from insurance_bot.index.embeddings import Embedder
from insurance_bot.index.vectors import vector_search

CANDIDATES = 40  # how deep each ranking is read
RRF_K = 60  # usual constant: how quickly lower positions lose weight

# Any word may match, but rare words count more: the sum over the query's words of
# idf (how rare the word is) times ts_rank (title/heading/body weight, length-normalized).
# Without idf, "Übernimmt die TK die Kosten für ..." would match every benefit page alike.
# Longer words also match as prefixes (":*"), because the German stemmer leaves
# "Arzneimittel" and "Arzneimitteln" apart.
KEYWORD_SQL = """
WITH words AS (
    SELECT (quote_literal(lexeme)
            || CASE WHEN length(lexeme) >= 5 THEN ':*' ELSE '' END)::tsquery AS word
    FROM unnest(to_tsvector('german', %(query)s))
), weighted AS (
    SELECT word, ln(1 + (SELECT count(*) FROM passages WHERE insurer_id = %(insurer_id)s)::float
                    / (1 + (SELECT count(*) FROM passages
                            WHERE insurer_id = %(insurer_id)s AND search_vector @@ word))) AS idf
    FROM words
)
SELECT p.chunk_id, p.insurer_id, p.title, p.heading, p.heading_path, p.source_url, p.final_url,
       p.text, regexp_replace(p.text, '^#+ [^\\n]*\\n+', '') AS excerpt,
       sum(w.idf * ts_rank(p.search_vector, w.word, 1)) AS rank
FROM passages p JOIN weighted w ON p.search_vector @@ w.word
WHERE p.insurer_id = %(insurer_id)s
GROUP BY p.chunk_id
ORDER BY rank DESC, p.chunk_id
LIMIT %(limit)s
"""


PAGES_SQL = """
SELECT chunk_id, insurer_id, title, heading, heading_path, source_url, final_url, text,
       0::float AS rank
FROM passages
WHERE insurer_id = %(insurer_id)s AND final_url = ANY(%(urls)s)
ORDER BY final_url, chunk_index
"""


def read_pages(conn: psycopg.Connection, urls: list[str], insurer_id: str) -> list[dict]:
    """Reads every passage of some pages.

    Args:
        conn: An open connection.
        urls: Final URLs of the pages.
        insurer_id: Only this insurer's passages are read.

    Returns:
        Rows like ``hybrid_search`` returns, in page order, with ``rank`` 0.
    """
    with conn.cursor(row_factory=dict_row) as cur:
        return cur.execute(PAGES_SQL, {"urls": urls, "insurer_id": insurer_id}).fetchall()


def fuse_rankings(rankings: Sequence[Sequence[dict]], limit: int) -> list[dict]:
    """Combines rankings with reciprocal rank fusion.

    Args:
        rankings: Result lists, each best first. Rows need ``chunk_id`` and ``text``.
        limit: Maximum number of results.

    Returns:
        The best rows with ``rank`` set to the fused score. If several passages
        have the same text (TK repeats answers on several pages), only the best
        is kept.
    """
    scores: dict[str, float] = {}
    rows: dict[str, dict] = {}
    for ranking in rankings:
        for position, row in enumerate(ranking, start=1):
            chunk_id = row["chunk_id"]
            scores[chunk_id] = scores.get(chunk_id, 0.0) + 1 / (RRF_K + position)
            rows.setdefault(chunk_id, row)
    best, seen_texts = [], set()
    for chunk_id in sorted(scores, key=lambda c: (-scores[c], c)):
        body = body_text(rows[chunk_id]["text"])
        if body in seen_texts:
            continue
        seen_texts.add(body)
        best.append({**rows[chunk_id], "rank": scores[chunk_id]})
        if len(best) == limit:
            break
    return best


def body_text(text: str) -> str:
    """Returns a passage's text without its heading line, for spotting duplicates."""
    lines = text.split("\n")
    return " ".join(" ".join(lines[1:] if lines[0].startswith("#") else lines).split())


def hybrid_search(conn: psycopg.Connection, embedder: Embedder, query: str, insurer_id: str,
                  limit: int) -> list[dict]:
    """Searches one insurer's passages by meaning and by words.

    Args:
        conn: An open connection.
        embedder: The model that embedded the passages.
        query: A German question or search query.
        insurer_id: Only this insurer's passages are searched.
        limit: Maximum number of results.

    Returns:
        Rows like ``vector_search`` returns, best first. ``rank`` is the fused score.
    """
    by_meaning = vector_search(conn, embedder, query, insurer_id, CANDIDATES)
    with conn.cursor(row_factory=dict_row) as cur:
        by_words = cur.execute(KEYWORD_SQL, {"query": query, "insurer_id": insurer_id,
                                             "limit": CANDIDATES}).fetchall()
    return fuse_rankings([by_meaning, by_words], limit)
