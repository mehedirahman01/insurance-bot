"""End-to-end benchmark runs against PostgreSQL with an offline stand-in model.

Skipped unless TEST_DATABASE_URL points at PostgreSQL with pgvector.
"""

import json
import re

import pytest
from psycopg.conninfo import make_conninfo

from insurance_bot.eval.retrieval import main
from insurance_bot.index import db, vectors
from insurance_bot.index.passages_file import DocumentBatch

pytestmark = pytest.mark.postgres

A = "https://www.tk.de/techniker/pflegezeit"
B = "https://www.tk.de/techniker/pflegeberatung"


@pytest.fixture
def setup(conn, passage_factory, hashing_embedder, monkeypatch, tmp_path):
    import os

    try:
        vectors.ensure_vector_schema(conn)
    except RuntimeError as error:
        pytest.skip(str(error))
    db.index_document(conn, DocumentBatch("tk", A, (
        passage_factory(A, 0, "Plötzlicher Pflegefall in der Familie.", heading="Pflegezeit"),
        passage_factory(A, 1, "Nahe Angehörige sind Eltern, Großeltern und Geschwister.",
                        heading="Wer sind nahe Angehörige?"),
    )))
    db.index_document(conn, DocumentBatch("tk", B, (
        passage_factory(B, 0, "Die Pflegeberaterin kommt auf Wunsch nach Hause.", heading="Hausbesuch"),
    )))
    schema = conn.execute("SELECT current_schema()").fetchone()[0]
    monkeypatch.setenv("DATABASE_URL", make_conninfo(
        os.environ["TEST_DATABASE_URL"], options=f"-c search_path={schema},public"))

    benchmark = {
        "name": "mini", "version": 1, "status": "reviewed", "insurer_id": "tk", "top_k": 5,
        "cases": [
            {"id": "relatives", "question_en": "close relative care leave",
             "question_de": "Wer zählt als naher Angehöriger?",
             "expected": {"heading": "Wer sind nahe Angehörige?", "final_url": A}},
            {"id": "home", "question_en": "advisor visit home",
             "question_de": "Kommt die Pflegeberaterin nach Hause?",
             "expected": {"heading": "Hausbesuch", "final_url": B}},
        ],
    }
    path = tmp_path / "mini.json"
    path.write_text(json.dumps(benchmark, ensure_ascii=False), encoding="utf-8")
    return conn, path, benchmark


REWRITES = {"close relative care leave": "Wer sind nahe Angehörige?",
            "advisor visit home": "Hausbesuch der Pflegeberaterin"}


def run(path, hashing_embedder, *extra):
    return main([str(path), *extra], embedder_factory=lambda _: hashing_embedder,
                rewriter_factory=lambda _model: REWRITES.__getitem__)


def test_needs_fresh_embeddings_first(setup, hashing_embedder, capsys):
    conn, path, _ = setup
    assert run(path, hashing_embedder) == 1
    assert "Run: python -m insurance_bot.index embed" in capsys.readouterr().err


def test_full_run_reports_ranks_and_saves_results(setup, hashing_embedder, tmp_path, capsys):
    conn, path, _ = setup
    list(vectors.embed_pending(conn, hashing_embedder))
    out = tmp_path / "results.json"

    assert run(path, hashing_embedder, "--out", str(out)) == 0

    report = capsys.readouterr().out
    assert "[relatives] expected: Wer sind nahe Angehörige?" in report
    assert re.search(r"de_keyword +rank 1", report)
    assert "Summary (2 cases):" in report and "en_vector" in report and "de_vector" in report
    saved = json.loads(out.read_text(encoding="utf-8"))
    assert saved["top_k"] == 5 and saved["passages"] == 3
    assert {r["method"] for r in saved["results"]} == {
        "en_vector", "de_keyword", "de_vector", "en_rewrite_de_vector"}
    assert len(saved["results"]) == 8
    assert saved["rewrite_model"] == "claude-haiku-5-5"
    assert "German rewrite: Hausbesuch der Pflegeberaterin" in report
    rewritten = [r for r in saved["results"] if r["method"] == "en_rewrite_de_vector"]
    assert [r["query"] for r in rewritten] == list(REWRITES.values())


def test_skip_rewrite_runs_the_three_methods(setup, hashing_embedder, tmp_path):
    conn, path, _ = setup
    list(vectors.embed_pending(conn, hashing_embedder))
    out = tmp_path / "results.json"

    assert main([str(path), "--skip-rewrite", "--out", str(out)],
                embedder_factory=lambda _: hashing_embedder,
                rewriter_factory=lambda _model: pytest.fail("rewriter must not be built")) == 0
    saved = json.loads(out.read_text(encoding="utf-8"))
    assert {r["method"] for r in saved["results"]} == {"en_vector", "de_keyword", "de_vector"}
    assert saved["rewrite_model"] is None


def test_draft_benchmarks_need_allow_draft(setup, hashing_embedder, capsys):
    conn, path, benchmark = setup
    path.write_text(json.dumps({**benchmark, "status": "draft"}), encoding="utf-8")

    assert run(path, hashing_embedder) == 1
    assert "status 'draft'" in capsys.readouterr().err


def test_unknown_reference_is_reported(setup, hashing_embedder, capsys):
    conn, path, benchmark = setup
    benchmark["cases"][0]["expected"]["heading"] = "Gibt es nicht"
    path.write_text(json.dumps(benchmark), encoding="utf-8")

    assert run(path, hashing_embedder) == 1
    assert "not found in the database for: relatives" in capsys.readouterr().err
