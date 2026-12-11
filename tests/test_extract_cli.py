"""Tests for the extraction command: batch handling and reporting."""

import json
from pathlib import Path

from insurance_bot.extract.cli import ExtractionReport, extract_documents, main


def write_batch(tmp_path: Path, tk_style_html: bytes) -> Path:
    """Creates a records file with one good, one missing, one empty and one broken line."""
    raw = tmp_path / "data/raw/tk"
    raw.mkdir(parents=True)
    (raw / "good.html").write_bytes(tk_style_html)
    (raw / "empty.html").write_bytes(b"<html><body><nav>Menu</nav></body></html>")
    records = [
        {"insurer_id": "tk", "source_url": "https://www.tk.de/a", "final_url": "https://www.tk.de/a2",
         "http_status": 200, "content_type": "text/html", "raw_path": "data/raw/tk/good.html"},
        {"insurer_id": "tk", "source_url": "https://www.tk.de/b", "raw_path": "data/raw/tk/missing.html"},
        {"insurer_id": "tk", "source_url": "https://www.tk.de/c", "raw_path": "data/raw/tk/empty.html"},
    ]
    path = tmp_path / "data/records.jsonl"
    lines = [json.dumps(r) for r in records] + ["{not json", json.dumps({"insurer_id": "tk"})]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def test_batch_continues_and_reports_problems_separately(tmp_path, tk_style_html):
    records = write_batch(tmp_path, tk_style_html)
    report = ExtractionReport()

    documents = list(extract_documents(records.read_text().splitlines(), tmp_path, report))

    assert [d["source_url"] for d in documents] == ["https://www.tk.de/a"]
    assert report.extracted == 1
    assert report.missing_files == ["data/raw/tk/missing.html"]
    assert report.empty == ["https://www.tk.de/c"]
    assert [r.split(":")[0] for r in report.invalid_records] == ["line 4", "line 5"]


def test_document_has_the_agreed_fields(tmp_path, tk_style_html):
    records = write_batch(tmp_path, tk_style_html)
    [document] = extract_documents(records.read_text().splitlines(), tmp_path, ExtractionReport())

    assert document == {
        "insurer_id": "tk",
        "source_url": "https://www.tk.de/a",
        "final_url": "https://www.tk.de/a2",
        "raw_path": "data/raw/tk/good.html",
        "title": "Musterleistung",
        "text": document["text"],
    }
    assert document["text"].startswith("# Musterleistung")


def test_main_writes_jsonl_and_prints_counts(tmp_path, tk_style_html, monkeypatch, capsys):
    write_batch(tmp_path, tk_style_html)
    monkeypatch.chdir(tmp_path)

    assert main([]) == 0

    out = Path("data/extracted/documents.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(out) == 1 and json.loads(out[0])["title"] == "Musterleistung"
    printed = capsys.readouterr().out
    assert "Extracted:       1" in printed
    assert "Missing files:   1" in printed
    assert "Empty text:      1" in printed
    assert "Invalid records: 2" in printed


def test_missing_records_file_fails_with_a_hint(tmp_path, capsys):
    assert main(["--records", str(tmp_path / "nope.jsonl")]) == 1
    assert "Run the fetch spider" in capsys.readouterr().err


def test_page_recorded_twice_gives_one_document(tmp_path, tk_style_html):
    (tmp_path / "good.html").write_bytes(tk_style_html)
    page = {"insurer_id": "tk", "final_url": "https://www.tk.de/new", "raw_path": "good.html"}
    lines = [json.dumps({**page, "source_url": f"https://www.tk.de/{name}"}) for name in ("old", "new")]

    documents = list(extract_documents(lines, tmp_path, ExtractionReport()))
    assert [d["source_url"] for d in documents] == ["https://www.tk.de/new"]
