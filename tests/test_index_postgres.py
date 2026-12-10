"""Database tests for indexing and search.

They need a PostgreSQL server and are skipped unless TEST_DATABASE_URL is set,
for example after ``docker compose up -d``:

    TEST_DATABASE_URL=postgresql://insurance_bot:PASSWORD@localhost:5433/insurance_bot python -m pytest -m postgres

Each test works in its own temporary schema, which is dropped afterwards,
so the real ``passages`` table is never touched.
"""

import pytest

from insurance_bot.index import db
from insurance_bot.index.passages_file import DocumentBatch

pytestmark = pytest.mark.postgres

A = "https://www.tk.de/techniker/pflegezeit"
B = "https://www.tk.de/techniker/pflegeberatung"


def doc(url, *passages):
    return DocumentBatch("tk", url, tuple(passages))


@pytest.fixture
def pflegezeit(passage_factory):
    return doc(
        A,
        passage_factory(A, 0, "Plötzlicher Pflegefall in der Familie?", heading="Pflegezeit"),
        passage_factory(A, 1, "Alle nahen Angehörigen haben wir aufgelistet.\n\n- Großeltern\n- Eltern",
                        heading="Wer sind nahe Angehörige?"),
        passage_factory(A, 2, "Das zinslose Darlehen gleicht Verdienstausfall aus.",
                        heading="Was ist die Familienpflegezeit?"),
    )


def test_reimport_creates_no_duplicates(conn, pflegezeit):
    first = db.index_document(conn, pflegezeit)
    second = db.index_document(conn, pflegezeit)

    assert (first.inserted, first.unchanged) == (3, 0)
    assert (second.inserted, second.updated, second.unchanged, second.deleted) == (0, 0, 3, 0)
    assert db.count_passages(conn) == 3


def test_reindex_updates_changed_and_removes_obsolete(conn, pflegezeit, passage_factory):
    db.index_document(conn, pflegezeit)
    other = doc(B, passage_factory(B, 0, "Pflegeberatung zu Hause."))
    db.index_document(conn, other)

    changed = passage_factory(A, 1, "Neue Liste der nahen Angehörigen.", heading="Wer sind nahe Angehörige?")
    result = db.index_document(conn, doc(A, pflegezeit.passages[0], changed))

    assert (result.inserted, result.updated, result.unchanged, result.deleted) == (0, 1, 1, 1)
    rows = conn.execute(
        "SELECT final_url, chunk_index, text FROM passages ORDER BY final_url, chunk_index"
    ).fetchall()
    assert rows == [
        (B, 0, "## Abschnitt\n\nPflegeberatung zu Hause."),  # absent from the batch: untouched
        (A, 0, pflegezeit.passages[0]["text"]),
        (A, 1, changed["text"]),
    ]


def test_failed_reindex_keeps_the_old_passages(conn, pflegezeit, passage_factory):
    db.index_document(conn, pflegezeit)
    broken = passage_factory(A, 0, "Text mit NUL \x00 Zeichen")  # PostgreSQL rejects NUL bytes

    with pytest.raises(Exception):
        db.index_document(conn, doc(A, broken))

    assert db.count_passages(conn) == 3
    assert conn.execute("SELECT text FROM passages WHERE chunk_index = 0").fetchone()[0] == (
        pflegezeit.passages[0]["text"]
    )


def test_search_ranks_the_matching_section_first(conn, pflegezeit):
    db.index_document(conn, pflegezeit)

    results, mode = db.search(conn, "nahe Angehörige Pflegezeit", "tk", 5)

    assert mode == "all words"
    assert results[0]["heading"] == "Wer sind nahe Angehörige?"
    assert results[0]["final_url"] == A
    assert "**nahen**" in results[0]["excerpt"]


def test_search_filters_by_insurer(conn, pflegezeit, passage_factory):
    db.index_document(conn, pflegezeit)
    url = "https://www.example-kasse.de/pflegezeit"
    db.index_document(conn, DocumentBatch("other", url, (
        passage_factory(url, 0, "Nahe Angehörige und Pflegezeit.", insurer_id="other"),
    )))

    results, _ = db.search(conn, "nahe Angehörige", "tk", 10)
    assert {r["final_url"] for r in results} == {A}
    assert db.search(conn, "nahe Angehörige", "unknown", 10) == ([], "all words")


def test_search_falls_back_to_any_word_and_respects_limit(conn, pflegezeit):
    db.index_document(conn, pflegezeit)

    results, mode = db.search(conn, "Darlehen Zahnersatz", "tk", 1)

    assert mode == "any word"
    assert len(results) == 1
    assert results[0]["heading"] == "Was ist die Familienpflegezeit?"
