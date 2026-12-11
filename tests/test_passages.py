"""Tests for heading-aware chunking, using synthetic documents only."""

import re

import pytest

from insurance_bot.chunk.passages import (
    chunk_document,
    group_units,
    make_chunk_id,
    section_texts,
    split_sections,
)


def test_sections_follow_headings_in_order(extracted_document):
    sections = split_sections(extracted_document["text"])

    assert [s.heading_path for s in sections] == [
        ("Musterleistung",),
        ("Musterleistung", "Wer hat Anspruch?"),
        ("Musterleistung", "Leistungen", "Zuschuss"),  # "## Leistungen" has no own text
        ("Musterleistung", "Sehr lange Erklärung"),
    ]


def test_every_passage_starts_with_its_heading(extracted_document):
    for passage in chunk_document(extracted_document):
        level = len(passage["heading_path"])
        assert passage["text"].startswith("#" * level + " " + passage["heading"] + "\n\n")


def test_list_stays_with_its_introduction(extracted_document):
    passages = chunk_document(extracted_document)
    anspruch = next(p for p in passages if p["heading"] == "Wer hat Anspruch?")

    assert anspruch["text"] == (
        "## Wer hat Anspruch?\n\n"
        "Anspruch haben folgende Personen:\n\n"
        "- Versicherte\n- Familienversicherte\n  1. Kinder\n  2. Ehepartner\n\n"
        "Der Antrag ist formlos."
    )


def test_list_is_grouped_with_preceding_paragraph():
    assert group_units(["Intro:", "- a\n- b", "Danach.", "- c"]) == [
        "Intro:\n\n- a\n- b", "Danach.\n\n- c",
    ]


def test_long_section_splits_at_paragraph_boundaries(extracted_document):
    passages = chunk_document(extracted_document, max_chars=700)
    long_parts = [p for p in passages if p["heading"] == "Sehr lange Erklärung"]

    assert len(long_parts) > 1
    for part in long_parts:
        assert len(part["text"]) <= 700
        body = part["text"].split("\n\n", 1)[1]
        assert re.match(r"^Absatz \d\.", body)  # each part starts at a paragraph
        assert body.endswith(".")
    rejoined = "\n\n".join(p["text"].split("\n\n", 1)[1] for p in long_parts)
    assert rejoined == extracted_document["text"].split("## Sehr lange Erklärung\n\n")[1]


def test_oversized_paragraph_splits_at_sentences():
    from insurance_bot.chunk.passages import Section

    paragraph = " ".join(f"Satz {n} hat genau ein paar Wörter." for n in range(40))
    texts = section_texts(Section(("Titel",), 1, (paragraph,)), max_chars=300)

    assert len(texts) > 1
    assert all(len(t) <= 300 and t.startswith("# Titel\n\n") and t.endswith(".") for t in texts)


def test_long_list_repeats_its_introduction():
    from insurance_bot.chunk.passages import Section

    items = "\n".join(f"- Punkt Nummer {n} mit etwas Text" for n in range(30))
    texts = section_texts(Section(("Liste",), 2, ("Folgende Punkte gelten:", items)), max_chars=300)

    assert len(texts) > 1
    assert all(t.startswith("## Liste\n\nFolgende Punkte gelten:\n\n- ") for t in texts)
    assert sum(t.count("\n- ") for t in texts) == 30  # no item lost or duplicated


def test_passage_fields(extracted_document):
    first = chunk_document(extracted_document)[0]

    assert set(first) == {
        "chunk_id", "insurer_id", "source_url", "final_url", "title", "heading",
        "heading_path", "chunk_index", "text", "content_hash",
    }
    assert first["title"] == "Musterleistung"
    assert first["final_url"] == "https://www.tk.de/techniker/muster-2"


def test_ids_are_stable_and_unique(extracted_document):
    first_run = chunk_document(extracted_document)
    second_run = chunk_document(dict(extracted_document))

    assert first_run == second_run
    ids = [p["chunk_id"] for p in first_run]
    assert len(set(ids)) == len(ids)
    assert ids[0] == make_chunk_id("tk", "https://www.tk.de/techniker/muster-2", 0)


def test_ids_differ_between_documents(extracted_document):
    other = {**extracted_document, "final_url": "https://www.tk.de/techniker/anders"}
    assert chunk_document(extracted_document)[0]["chunk_id"] != chunk_document(other)[0]["chunk_id"]


@pytest.mark.parametrize("text", ["", "   ", "# Nur eine Überschrift"])
def test_documents_without_body_give_no_passages(extracted_document, text):
    assert chunk_document({**extracted_document, "text": text}) == []


def test_text_before_first_heading_is_kept(extracted_document):
    [passage] = chunk_document({**extracted_document, "text": "Ohne Überschrift."})
    assert passage["heading"] == "" and passage["text"] == "Ohne Überschrift."


def test_skipped_sections_leave_other_ids_unchanged(extracted_document):
    everything = chunk_document(extracted_document)
    kept = chunk_document(extracted_document, skip_headings=frozenset({"Wer hat Anspruch?"}))
    assert kept == [p for p in everything if p["heading"] != "Wer hat Anspruch?"] != everything
