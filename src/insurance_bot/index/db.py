"""PostgreSQL storage and German full-text search for passages."""

from dataclasses import dataclass

import psycopg
from psycopg.rows import dict_row

from insurance_bot.index.passages_file import DocumentBatch, headings_text

TEXT_SEARCH_CONFIG = "german"

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS passages (
    chunk_id      text PRIMARY KEY,
    insurer_id    text NOT NULL,
    source_url    text NOT NULL,
    final_url     text NOT NULL,
    title         text NOT NULL,
    heading       text NOT NULL,
    heading_path  text[] NOT NULL,
    chunk_index   integer NOT NULL CHECK (chunk_index >= 0),
    text          text NOT NULL,
    content_hash  text NOT NULL,
    -- Title weighs most (A), then headings (B), then body text (C).
    search_vector tsvector NOT NULL,
    indexed_at    timestamptz NOT NULL DEFAULT now(),
    UNIQUE (insurer_id, final_url, chunk_index)
);
CREATE INDEX IF NOT EXISTS passages_search_vector_idx ON passages USING gin (search_vector);
CREATE INDEX IF NOT EXISTS passages_document_idx ON passages (insurer_id, final_url);
"""

DELETE_OBSOLETE_SQL = """
DELETE FROM passages
WHERE insurer_id = %(insurer_id)s AND final_url = %(final_url)s
  AND NOT (chunk_id = ANY(%(keep_ids)s))
"""

UPSERT_SQL = """
INSERT INTO passages AS p (
    chunk_id, insurer_id, source_url, final_url, title, heading, heading_path,
    chunk_index, text, content_hash, search_vector
) VALUES (
    %(chunk_id)s, %(insurer_id)s, %(source_url)s, %(final_url)s, %(title)s, %(heading)s,
    %(heading_path)s, %(chunk_index)s, %(text)s, %(content_hash)s,
    setweight(to_tsvector('german', %(title)s), 'A')
    || setweight(to_tsvector('german', %(headings)s), 'B')
    || setweight(to_tsvector('german', %(text)s), 'C')
)
ON CONFLICT (chunk_id) DO UPDATE SET
    insurer_id = EXCLUDED.insurer_id, source_url = EXCLUDED.source_url,
    final_url = EXCLUDED.final_url, title = EXCLUDED.title, heading = EXCLUDED.heading,
    heading_path = EXCLUDED.heading_path, chunk_index = EXCLUDED.chunk_index,
    text = EXCLUDED.text, content_hash = EXCLUDED.content_hash,
    search_vector = EXCLUDED.search_vector, indexed_at = now()
WHERE (p.insurer_id, p.source_url, p.final_url, p.title, p.heading, p.heading_path,
       p.chunk_index, p.text, p.content_hash)
      IS DISTINCT FROM
      (EXCLUDED.insurer_id, EXCLUDED.source_url, EXCLUDED.final_url, EXCLUDED.title,
       EXCLUDED.heading, EXCLUDED.heading_path, EXCLUDED.chunk_index, EXCLUDED.text,
       EXCLUDED.content_hash)
RETURNING (xmax = 0) AS inserted
"""

# websearch_to_tsquery understands plain words, "quoted phrases" and -minus.
# All words must match (AND). If nothing matches, search() retries with OR.
SEARCH_SQL = """
WITH q AS (SELECT {query_expr} AS query,
                  -- highlight any query word, even when ranking needs all of them
                  replace(websearch_to_tsquery('german', %(query)s)::text, ' & ', ' | ')::tsquery
                      AS highlight)
SELECT chunk_id, title, heading, final_url,
       ts_rank_cd(search_vector, q.query) AS rank,
       ts_headline('german',
                   regexp_replace(text, '^#+ [^\\n]*\\n+', ''),
                   q.highlight,
                   'MaxWords=35, MinWords=15, MaxFragments=2, FragmentDelimiter=" … ",
                    StartSel=**, StopSel=**') AS excerpt
FROM passages, q
WHERE insurer_id = %(insurer_id)s AND search_vector @@ q.query
ORDER BY rank DESC, chunk_id
LIMIT %(limit)s
"""
AND_QUERY = "websearch_to_tsquery('german', %(query)s)"
OR_QUERY = "replace(websearch_to_tsquery('german', %(query)s)::text, ' & ', ' | ')::tsquery"


@dataclass
class DocumentResult:
    """Changes made for one document.

    Attributes:
        final_url: The document.
        inserted: New passages.
        updated: Existing passages whose content or metadata changed.
        unchanged: Passages that were already up to date.
        deleted: Old passages no longer in the document.
    """

    final_url: str
    inserted: int = 0
    updated: int = 0
    unchanged: int = 0
    deleted: int = 0


def connect(url: str) -> psycopg.Connection:
    """Opens a connection.

    Args:
        url: A ``postgresql://`` URL.

    Returns:
        An open connection (use it in a ``with`` block).

    Raises:
        RuntimeError: If the database can't be reached. The message suggests
            starting Docker Compose.
    """
    try:
        return psycopg.connect(url, connect_timeout=5)
    except psycopg.OperationalError as error:
        raise RuntimeError(
            f"Could not connect to PostgreSQL ({error}). "
            "Is it running? Try: docker compose up -d"
        ) from None


def ensure_schema(conn: psycopg.Connection) -> None:
    """Creates the passages table and indexes if they don't exist yet.

    Args:
        conn: An open connection.
    """
    with conn.transaction():
        conn.execute(SCHEMA_SQL)


def index_document(conn: psycopg.Connection, document: DocumentBatch) -> DocumentResult:
    """Replaces one document's passages in a single transaction.

    Passages from this import are inserted or updated; passages of the same
    document that are no longer present are deleted. Other documents are
    not touched. If anything fails, the document keeps its old passages.

    Args:
        conn: An open connection.
        document: The complete set of passages for one document.

    Returns:
        Counts of inserted, updated, unchanged and deleted passages.
    """
    result = DocumentResult(final_url=document.final_url)
    with conn.transaction():
        deleted = conn.execute(DELETE_OBSOLETE_SQL, {
            "insurer_id": document.insurer_id,
            "final_url": document.final_url,
            "keep_ids": [p["chunk_id"] for p in document.passages],
        })
        result.deleted = deleted.rowcount
        for passage in document.passages:
            row = conn.execute(UPSERT_SQL, {**passage, "headings": headings_text(passage)}).fetchone()
            if row is None:
                result.unchanged += 1
            elif row[0]:
                result.inserted += 1
            else:
                result.updated += 1
    return result


def count_passages(conn: psycopg.Connection, insurer_id: str | None = None) -> int:
    """Counts stored passages.

    Args:
        conn: An open connection.
        insurer_id: Count only this insurer, or all when None.

    Returns:
        The number of rows.
    """
    if insurer_id is None:
        return conn.execute("SELECT count(*) FROM passages").fetchone()[0]
    return conn.execute(
        "SELECT count(*) FROM passages WHERE insurer_id = %s", (insurer_id,)
    ).fetchone()[0]


def search(conn: psycopg.Connection, query: str, insurer_id: str, limit: int) -> tuple[list[dict], str]:
    """Runs a German full-text search within one insurer.

    Tries all words first (AND). If that finds nothing, tries any word (OR).

    Args:
        conn: An open connection.
        query: Words to search for, e.g. ``"nahe Angehörige Pflegezeit"``.
        insurer_id: Only passages from this insurer are searched.
        limit: Maximum number of results.

    Returns:
        ``(results, mode)``: result dicts with ``chunk_id``, ``title``,
        ``heading``, ``final_url``, ``rank`` and ``excerpt``, best first;
        and ``"all words"`` or ``"any word"``.
    """
    params = {"query": query, "insurer_id": insurer_id, "limit": limit}
    with conn.cursor(row_factory=dict_row) as cur:
        for mode, expr in (("all words", AND_QUERY), ("any word", OR_QUERY)):
            rows = cur.execute(SEARCH_SQL.format(query_expr=expr), params).fetchall()
            if rows:
                return rows, mode
    return [], "all words"
