"""Database tests for embeddings and vector search, using an offline fake model.

Skipped unless TEST_DATABASE_URL points at PostgreSQL with pgvector.
"""

import pytest

from insurance_bot.index import db, vectors
from insurance_bot.index.__main__ import main
from insurance_bot.index.passages_file import DocumentBatch

pytestmark = pytest.mark.postgres

A = "https://www.tk.de/techniker/pflegezeit"
B = "https://www.tk.de/techniker/zahnersatz"


@pytest.fixture
def vconn(conn):
    try:
        vectors.ensure_vector_schema(conn)
    except RuntimeError as error:
        pytest.skip(str(error))
    return conn


@pytest.fixture
def indexed(vconn, passage_factory):
    pflege = DocumentBatch("tk", A, (
        passage_factory(A, 0, "Plötzlicher Pflegefall in der Familie.", heading="Pflegezeit"),
        passage_factory(A, 1, "Nahe Angehörige sind Eltern, Großeltern und Geschwister.",
                        heading="Wer sind nahe Angehörige?"),
    ))
    zahn = DocumentBatch("tk", B, (
        passage_factory(B, 0, "Festzuschuss für Kronen und Brücken.", heading="Zahnersatz"),
    ))
    for document in (pflege, zahn):
        db.index_document(vconn, document)
    return pflege, zahn


def test_embed_then_rerun_skips_unchanged(vconn, indexed, hashing_embedder):
    assert sum(vectors.embed_pending(vconn, hashing_embedder)) == 3
    assert sum(vectors.embed_pending(vconn, hashing_embedder)) == 0
    assert vectors.embedding_status(vconn, hashing_embedder.model_id) == {
        "passages": 3, "fresh": 3, "stale": 0, "missing": 0,
    }
    stored = vconn.execute(
        "SELECT count(*), min(dimensions), bool_and(e.content_hash = p.content_hash) "
        "FROM passage_embeddings e JOIN passages p USING (chunk_id)"
    ).fetchone()
    assert stored == (3, 64, True)


def test_passages_are_embedded_with_title_and_prefix(vconn, indexed, hashing_embedder):
    list(vectors.embed_pending(vconn, hashing_embedder))
    texts = [t for call in hashing_embedder.calls for t in call]
    assert "passage: Pflegezeit\n## Wer sind nahe Angehörige?\n\nNahe Angehörige sind Eltern, " \
           "Großeltern und Geschwister." in texts


def test_vector_search_ranks_by_meaning_and_filters_insurer(vconn, indexed, hashing_embedder, passage_factory):
    other = "https://www.andere-kasse.de/angehoerige"
    db.index_document(vconn, DocumentBatch("other", other, (
        passage_factory(other, 0, "Nahe Angehörige sind Eltern und Geschwister.", insurer_id="other"),
    )))
    list(vectors.embed_pending(vconn, hashing_embedder))

    results = vectors.vector_search(vconn, hashing_embedder, "nahe Angehörige Eltern", "tk", 5)

    assert results[0]["heading"] == "Wer sind nahe Angehörige?"
    assert {r["final_url"] for r in results} <= {A, B}
    assert {r["insurer_id"] for r in results} == {"tk"}
    # Everything the ask command needs to cite a passage:
    assert results[0]["text"].startswith("## Wer sind nahe Angehörige?")
    assert results[0]["heading_path"] == ["Pflegezeit", "Wer sind nahe Angehörige?"]
    assert results[0]["source_url"] == A
    assert vectors.rank_of_heading(results, "Wer sind nahe Angehörige?") == 1
    assert vectors.rank_of_heading(results, "Gibt es nicht") is None


def test_stale_embeddings_are_excluded_until_refreshed(vconn, indexed, hashing_embedder, passage_factory):
    pflege, _ = indexed
    list(vectors.embed_pending(vconn, hashing_embedder))
    changed = passage_factory(A, 1, "Neu: auch Schwiegereltern zählen dazu.", heading="Wer sind nahe Angehörige?")
    db.index_document(vconn, DocumentBatch("tk", A, (pflege.passages[0], changed)))

    assert vectors.embedding_status(vconn, hashing_embedder.model_id)["stale"] == 1
    results = vectors.vector_search(vconn, hashing_embedder, "Schwiegereltern", "tk", 5)
    assert "Wer sind nahe Angehörige?" not in [r["heading"] for r in results]

    assert sum(vectors.embed_pending(vconn, hashing_embedder)) == 1  # only the changed one
    results = vectors.vector_search(vconn, hashing_embedder, "Schwiegereltern", "tk", 5)
    assert results[0]["heading"] == "Wer sind nahe Angehörige?"


def test_deleted_passages_lose_their_embeddings(vconn, indexed, hashing_embedder):
    pflege, _ = indexed
    list(vectors.embed_pending(vconn, hashing_embedder))
    db.index_document(vconn, DocumentBatch("tk", A, pflege.passages[:1]))

    assert vconn.execute("SELECT count(*) FROM passage_embeddings").fetchone()[0] == 2


def test_models_are_tracked_separately(vconn, indexed, hashing_embedder):
    from conftest import HashingEmbedder

    list(vectors.embed_pending(vconn, hashing_embedder))
    other_model = HashingEmbedder(model_id="test/hashing-32", dimensions=32)

    assert vectors.embedding_status(vconn, other_model.model_id)["missing"] == 3
    assert sum(vectors.embed_pending(vconn, other_model)) == 3
    assert vectors.vector_search(vconn, other_model, "Zahnersatz", "tk", 1)[0]["heading"] == "Zahnersatz"


def test_compare_command_reports_ranks_and_misses(vconn, indexed, hashing_embedder, monkeypatch, capsys):
    list(vectors.embed_pending(vconn, hashing_embedder))
    import os

    from psycopg.conninfo import make_conninfo

    schema = vconn.execute("SELECT current_schema()").fetchone()[0]
    test_url = make_conninfo(os.environ["TEST_DATABASE_URL"], options=f"-c search_path={schema},public")
    monkeypatch.setenv("DATABASE_URL", test_url)

    code = main(["compare", "nahe Angehörige Eltern", "Kronen", "--insurer", "tk",
                 "--heading", "Wer sind nahe Angehörige?"],
                embedder_factory=lambda _: hashing_embedder)

    out = capsys.readouterr().out
    assert code == 0
    assert "keyword  rank 1" in out and "vector   rank 1" in out
    assert "miss" in out  # "Kronen" does not find the relatives passage by keyword
