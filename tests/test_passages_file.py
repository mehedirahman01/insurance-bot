"""Tests for reading passages.jsonl before indexing (no database needed)."""

import json

from insurance_bot.index.__main__ import shorten_excerpt
from insurance_bot.index.passages_file import ReadReport, headings_text, read_documents

A = "https://www.tk.de/techniker/a"
B = "https://www.tk.de/techniker/b"


def lines_for(*passages):
    return [json.dumps(p, ensure_ascii=False) for p in passages]


def test_passages_are_grouped_per_document_in_order(passage_factory):
    lines = lines_for(
        passage_factory(A, 1, "zwei"), passage_factory(B, 0, "anders"), passage_factory(A, 0, "eins"),
    )
    documents = read_documents(lines, ReadReport())

    assert [(d.final_url, [p["chunk_index"] for p in d.passages]) for d in documents] == [
        (A, [0, 1]), (B, [0]),
    ]


def test_bad_lines_are_reported_and_skipped(passage_factory):
    good = passage_factory(A, 0, "eins")
    no_text = {**passage_factory(A, 1, "x"), "text": ""}
    bad_index = {**passage_factory(A, 2, "y"), "chunk_index": "2"}
    report = ReadReport()

    documents = read_documents(["{oops", *lines_for(good, no_text, bad_index)], report)

    assert [len(d.passages) for d in documents] == [1]
    assert [r.split(":")[0] for r in report.invalid_lines] == ["line 1", "line 3", "line 4"]


def test_document_with_repeated_chunk_id_is_skipped_whole(passage_factory):
    first = passage_factory(A, 0, "eins")
    repeat = {**passage_factory(A, 1, "zwei"), "chunk_id": first["chunk_id"]}
    report = ReadReport()

    documents = read_documents(lines_for(first, repeat, passage_factory(B, 0, "b")), report)

    assert [d.final_url for d in documents] == [B]
    assert report.invalid_documents == [f"{A}: repeated chunk_id or chunk_index"]


def test_headings_text_joins_the_path(passage_factory):
    passage = passage_factory(A, 0, "x", heading="Wer sind nahe Angehörige?")
    assert headings_text(passage) == "Pflegezeit / Wer sind nahe Angehörige?"


def test_excerpt_is_shortened_at_a_word():
    text = "Wort " * 100
    short = shorten_excerpt(text, max_chars=40)
    assert len(short) <= 42 and short.endswith(" …") and "  " not in short
    assert shorten_excerpt("  kurz \n text ") == "kurz text"
