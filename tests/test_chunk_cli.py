"""Tests for the chunking command: output file, report and repeat runs."""

import json
from pathlib import Path

from insurance_bot.chunk.cli import main


def write_documents(tmp_path: Path, document: dict) -> Path:
    path = tmp_path / "data/extracted/documents.jsonl"
    path.parent.mkdir(parents=True)
    lines = [
        json.dumps(document, ensure_ascii=False),
        "{broken",
        json.dumps({**document, "source_url": "https://www.tk.de/leer", "text": "# Nur Titel"}),
    ]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def test_running_twice_gives_identical_output(tmp_path, extracted_document, monkeypatch, capsys):
    write_documents(tmp_path, extracted_document)
    monkeypatch.chdir(tmp_path)
    out = Path("data/chunks/passages.jsonl")

    assert main([]) == 0
    first = out.read_bytes()
    assert main([]) == 0

    assert out.read_bytes() == first
    passages = [json.loads(line) for line in first.decode().splitlines()]
    assert [p["chunk_index"] for p in passages] == list(range(len(passages)))
    printed = capsys.readouterr().out
    assert f"Passages: {len(passages)} from 2 documents" in printed
    assert "No passages:     1" in printed
    assert "Invalid records: 1" in printed


def test_missing_documents_file_fails_with_a_hint(tmp_path, capsys):
    assert main(["--documents", str(tmp_path / "nope.jsonl")]) == 1
    assert "extract.cli" in capsys.readouterr().err


def test_tiny_max_chars_is_rejected(tmp_path, capsys):
    assert main(["--max-chars", "50"]) == 1
