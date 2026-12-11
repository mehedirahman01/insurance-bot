"""Offline tests for removing repeated evidence."""

from insurance_bot.ask.answer import answer_request, number_passages
from insurance_bot.ask.evidence import drop_repeated


def passage(chunk_id, text, path=("Seite", "Frage")):
    return {"chunk_id": chunk_id, "insurer_id": "tk", "title": path[0], "heading": path[-1],
            "heading_path": list(path), "source_url": "https://www.tk.de/a",
            "final_url": "https://www.tk.de/a", "text": text, "rank": 0.5}


def ids(rows):
    return [row["chunk_id"] for row in rows]


SHORT = "## Frage\n\nSie zahlen 10 Prozent, mindestens 5 Euro."
LONG = "## Frage\n\nSie zahlen 10 Prozent, mindestens 5 Euro.\n\nKinder unter 18 zahlen nichts."


def test_a_shortened_copy_is_dropped_and_the_full_text_stays():
    assert ids(drop_repeated([passage("short", SHORT), passage("long", LONG)])) == ["long"]
    assert ids(drop_repeated([passage("long", LONG), passage("short", SHORT)])) == ["long"]


def test_identical_copies_keep_the_best_ranked():
    assert ids(drop_repeated([passage(name, SHORT) for name in "abc"])) == ["a"]


def test_a_chain_of_copies_keeps_the_longest():
    longest = LONG + " Das gilt auch im Ausland."
    rows = drop_repeated([passage("a", SHORT), passage("b", LONG), passage("c", longest)])
    assert ids(rows) == ["c"]


def test_different_amounts_conditions_and_exceptions_all_stay():
    rows = [passage("g3", "## Pflegegrad 3\n\nSie erhalten 599 Euro."),
            passage("g4", "## Pflegegrad 4\n\nSie erhalten 800 Euro."),
            passage("exception", "## Frage\n\nSie zahlen 10 Prozent, aber Kinder zahlen nichts."),
            passage("rule", SHORT)]
    assert drop_repeated(rows) == rows


def test_a_number_is_not_mistaken_for_part_of_a_longer_one():
    rows = [passage("a", "Ab 1"), passage("b", "Ab 18 Jahren")]
    assert drop_repeated(rows) == rows


def test_other_headings_of_a_dropped_copy_are_sent_along():
    own, other = ("Höhe", "Angestellte"), ("Höhe", "Selbstständige")
    rows = drop_repeated([passage("a", SHORT, own), passage("b", SHORT, other), passage("c", SHORT, own)])
    assert ids(rows) == ["a"] and rows[0]["also_under"] == [list(other)]

    [sent] = number_passages(rows)
    content = answer_request("Wie viel?", "de", [sent], "m")["messages"][0]["content"]
    assert "Selbstständige" in content
