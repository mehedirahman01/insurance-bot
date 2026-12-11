"""Tests for hybrid search: rank fusion offline, the query itself with PostgreSQL."""

import pytest

from insurance_bot.index import db, vectors
from insurance_bot.index.hybrid import fuse_rankings, hybrid_search, read_pages
from insurance_bot.index.passages_file import DocumentBatch


def row(chunk_id, text=None):
    return {"chunk_id": chunk_id, "text": text or f"## H\n\nText {chunk_id}", "rank": 0.5}


def ids(rows):
    return [r["chunk_id"] for r in rows]


def test_a_passage_found_by_both_searches_wins():
    assert ids(fuse_rankings([[row("a"), row("b")], [row("c"), row("b")]], 3))[0] == "b"


def test_one_search_finding_nothing_keeps_the_other_order():
    assert ids(fuse_rankings([[row("b"), row("a")], []], 5)) == ["b", "a"]


def test_repeated_answers_take_one_place():
    same = [row("a", "## Frage?\n\nGleiche  Antwort."), row("b", "### Andere Frage?\n\nGleiche Antwort."), row("c")]
    assert ids(fuse_rankings([same], 2)) == ["a", "c"]


@pytest.mark.postgres
def test_exact_words_and_insurer_filter(conn, hashing_embedder, passage_factory):
    url = "https://www.tk.de/zahn"
    passages = (passage_factory(url, 0, "Zuschuss zur Zahnreinigung im Jahr."),
                passage_factory(url, 1, "Eltern und Kinder."))
    other = passage_factory("https://other.example/z", 0, "Zahnreinigung", insurer_id="other")
    db.index_document(conn, DocumentBatch("tk", url, passages))
    db.index_document(conn, DocumentBatch("other", other["final_url"], (other,)))
    vectors.ensure_vector_schema(conn)
    list(vectors.embed_pending(conn, hashing_embedder))

    rows = hybrid_search(conn, hashing_embedder, "Wer zahlt die Zahnreinigung?", "tk", 5)
    assert rows[0]["chunk_id"] == passages[0]["chunk_id"]
    assert {r["insurer_id"] for r in rows} == {"tk"}
    assert {"heading_path", "source_url", "text", "excerpt", "rank"} <= set(rows[0])


@pytest.mark.postgres
def test_read_pages_returns_one_insurers_page_in_order(conn, passage_factory):
    url = "https://www.tk.de/seite"
    passages = tuple(passage_factory(url, n, f"Abschnitt {n}.") for n in range(3))
    db.ensure_schema(conn)
    db.index_document(conn, DocumentBatch("tk", url, passages))

    assert ids(read_pages(conn, [url], "tk")) == [p["chunk_id"] for p in passages]
    assert read_pages(conn, [url], "other") == []
