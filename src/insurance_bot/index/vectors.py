"""pgvector storage and vector search for passage embeddings."""

from collections.abc import Iterator

import psycopg
from psycopg.rows import dict_row

from insurance_bot.index.embeddings import Embedder, format_passage, to_pgvector

VECTOR_SCHEMA_SQL = """
CREATE EXTENSION IF NOT EXISTS vector;
CREATE TABLE IF NOT EXISTS passage_embeddings (
    chunk_id     text NOT NULL REFERENCES passages (chunk_id) ON DELETE CASCADE,
    model_id     text NOT NULL,
    content_hash text NOT NULL,      -- passages.content_hash when this was computed
    dimensions   integer NOT NULL,
    embedding    vector NOT NULL CHECK (vector_dims(embedding) = dimensions),
    embedded_at  timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (chunk_id, model_id)
);
"""

# An embedding is fresh when it was made from the passage's current text
# (same content_hash) and after the passage's last change (indexed_at).
FRESH_CONDITION = """
    e.model_id = %(model_id)s
    AND e.content_hash = p.content_hash
    AND e.embedded_at >= p.indexed_at
"""

PENDING_SQL = f"""
SELECT p.chunk_id, p.title, p.text, p.content_hash
FROM passages p
LEFT JOIN passage_embeddings e ON e.chunk_id = p.chunk_id AND {FRESH_CONDITION}
WHERE e.chunk_id IS NULL
  AND (%(insurer_id)s::text IS NULL OR p.insurer_id = %(insurer_id)s)
ORDER BY p.insurer_id, p.final_url, p.chunk_index
"""

STATUS_SQL = f"""
SELECT count(*) AS passages,
       count(*) FILTER (WHERE fresh.chunk_id IS NOT NULL) AS fresh,
       count(*) FILTER (WHERE fresh.chunk_id IS NULL AND anyemb.chunk_id IS NOT NULL) AS stale,
       count(*) FILTER (WHERE anyemb.chunk_id IS NULL) AS missing
FROM passages p
LEFT JOIN passage_embeddings fresh ON fresh.chunk_id = p.chunk_id
     AND fresh.model_id = %(model_id)s AND fresh.content_hash = p.content_hash
     AND fresh.embedded_at >= p.indexed_at
LEFT JOIN passage_embeddings anyemb ON anyemb.chunk_id = p.chunk_id
     AND anyemb.model_id = %(model_id)s
WHERE %(insurer_id)s::text IS NULL OR p.insurer_id = %(insurer_id)s
"""

UPSERT_EMBEDDING_SQL = """
INSERT INTO passage_embeddings (chunk_id, model_id, content_hash, dimensions, embedding, embedded_at)
VALUES (%(chunk_id)s, %(model_id)s, %(content_hash)s, %(dimensions)s, %(embedding)s::vector,
        clock_timestamp())
ON CONFLICT (chunk_id, model_id) DO UPDATE SET
    content_hash = EXCLUDED.content_hash, dimensions = EXCLUDED.dimensions,
    embedding = EXCLUDED.embedding, embedded_at = EXCLUDED.embedded_at
"""

VECTOR_SEARCH_SQL = f"""
SELECT p.chunk_id, p.insurer_id, p.title, p.heading, p.heading_path, p.source_url,
       p.final_url, p.text,
       regexp_replace(p.text, '^#+ [^\\n]*\\n+', '') AS excerpt,
       1 - (e.embedding <=> %(query_vector)s::vector) AS rank
FROM passage_embeddings e
JOIN passages p ON p.chunk_id = e.chunk_id
WHERE p.insurer_id = %(insurer_id)s AND {FRESH_CONDITION}
ORDER BY e.embedding <=> %(query_vector)s::vector, p.chunk_id
LIMIT %(limit)s
"""


def ensure_vector_schema(conn: psycopg.Connection) -> None:
    """Enables pgvector and creates the embeddings table if needed.

    Args:
        conn: An open connection (the ``passages`` table must exist).

    Raises:
        RuntimeError: If the pgvector extension isn't installed in the
            server. The message explains the Docker image upgrade.
    """
    try:
        with conn.transaction():
            conn.execute(VECTOR_SCHEMA_SQL)
    except psycopg.errors.FeatureNotSupported as error:
        raise RuntimeError(
            f"pgvector is not available in this PostgreSQL ({error}). Switch to the "
            "pgvector image: docker compose pull && docker compose up -d  (see README)"
        ) from None
    except psycopg.errors.UndefinedFile as error:
        raise RuntimeError(
            f"pgvector is not installed in this PostgreSQL ({error.diag.message_primary}). "
            "Switch to the pgvector image: docker compose pull && docker compose up -d  (see README)"
        ) from None


def embedding_status(conn: psycopg.Connection, model_id: str, insurer_id: str | None = None) -> dict:
    """Counts passages with fresh, stale and missing embeddings for a model.

    Args:
        conn: An open connection.
        model_id: The embedding model.
        insurer_id: Limit to one insurer, or None for all.

    Returns:
        Dict with ``passages``, ``fresh``, ``stale`` and ``missing``.
    """
    with conn.cursor(row_factory=dict_row) as cur:
        return cur.execute(STATUS_SQL, {"model_id": model_id, "insurer_id": insurer_id}).fetchone()


def pending_passages(conn: psycopg.Connection, model_id: str, insurer_id: str | None = None) -> list[dict]:
    """Lists passages that have no fresh embedding for this model.

    Args:
        conn: An open connection.
        model_id: The embedding model.
        insurer_id: Limit to one insurer, or None for all.

    Returns:
        Dicts with ``chunk_id``, ``title``, ``text`` and ``content_hash``.
    """
    with conn.cursor(row_factory=dict_row) as cur:
        return cur.execute(PENDING_SQL, {"model_id": model_id, "insurer_id": insurer_id}).fetchall()


def embed_pending(
    conn: psycopg.Connection, embedder: Embedder, insurer_id: str | None = None, batch_size: int = 16
) -> Iterator[int]:
    """Embeds every passage without a fresh embedding, one batch per transaction.

    Args:
        conn: An open connection.
        embedder: The model to use.
        insurer_id: Limit to one insurer, or None for all.
        batch_size: Passages per batch.

    Yields:
        The number of passages stored after each batch.
    """
    pending = pending_passages(conn, embedder.model_id, insurer_id)
    for start in range(0, len(pending), batch_size):
        batch = pending[start:start + batch_size]
        vectors = embedder.embed_passages([format_passage(p["title"], p["text"]) for p in batch])
        with conn.transaction():
            for passage, vector in zip(batch, vectors, strict=True):
                conn.execute(UPSERT_EMBEDDING_SQL, {
                    "chunk_id": passage["chunk_id"],
                    "model_id": embedder.model_id,
                    "content_hash": passage["content_hash"],
                    "dimensions": len(vector),
                    "embedding": to_pgvector(vector),
                })
        yield len(batch)


def vector_search(
    conn: psycopg.Connection, embedder: Embedder, query: str, insurer_id: str, limit: int
) -> list[dict]:
    """Finds the passages closest in meaning to the query, within one insurer.

    Only fresh embeddings take part, so passages changed since they were
    embedded are left out until ``embed`` runs again.

    Args:
        conn: An open connection.
        embedder: The same model that embedded the passages.
        query: The user's question, in any supported language.
        insurer_id: Only this insurer's passages are searched.
        limit: Maximum number of results.

    Returns:
        Result dicts with ``chunk_id``, ``insurer_id``, ``title``, ``heading``,
        ``heading_path``, ``source_url``, ``final_url``, ``text`` (the full
        passage), ``excerpt`` (without its heading line) and ``rank`` (cosine
        similarity, higher is closer).
    """
    params = {
        "query_vector": to_pgvector(embedder.embed_query(query)),
        "model_id": embedder.model_id,
        "insurer_id": insurer_id,
        "limit": limit,
    }
    with conn.cursor(row_factory=dict_row) as cur:
        return cur.execute(VECTOR_SEARCH_SQL, params).fetchall()


def rank_of_heading(results: list[dict], heading: str) -> int | None:
    """Finds the 1-based position of the first result with this heading.

    Args:
        results: Search results, best first.
        heading: Heading to look for, e.g. ``"Wer sind nahe Angehörige?"``.

    Returns:
        The rank, or None if it is not in the results (a miss).
    """
    for position, row in enumerate(results, start=1):
        if row["heading"] == heading:
            return position
    return None
