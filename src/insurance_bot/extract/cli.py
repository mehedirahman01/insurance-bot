"""Command line: extract title and text from crawled HTML pages, offline.

Reads crawl records (one JSON object per line, as written by the fetch or
page spider), opens each record's ``raw_path``, and writes one document
per successful extraction. Problems are counted and the batch continues.

Run it from the project root:

    python -m insurance_bot.extract.cli
    python -m insurance_bot.extract.cli --records data/records.jsonl --out data/extracted/documents.jsonl
"""

import argparse
import json
import sys
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from pathlib import Path

from insurance_bot.extract.html_text import extract_page
from insurance_bot.insurers import get_insurer

DEFAULT_RECORDS = Path("data/records.jsonl")
DEFAULT_OUT = Path("data/extracted/documents.jsonl")
REQUIRED_FIELDS = ("insurer_id", "source_url", "raw_path")


@dataclass
class ExtractionReport:
    """What happened to each record in one run.

    Attributes:
        extracted: Number of documents written.
        missing_files: ``raw_path`` values whose file does not exist.
        empty: ``source_url`` values whose page gave no text.
        invalid_records: ``"line N: reason"`` for lines we could not use.
    """

    extracted: int = 0
    missing_files: list[str] = field(default_factory=list)
    empty: list[str] = field(default_factory=list)
    invalid_records: list[str] = field(default_factory=list)


def extract_documents(
    record_lines: Iterable[str], base_dir: Path, report: ExtractionReport
) -> Iterator[dict]:
    """Turns crawl records into extracted documents, recording any problems.

    Args:
        record_lines: Lines of a crawl JSONL file.
        base_dir: Folder that relative ``raw_path`` values start from.
        report: Filled in as records are processed.

    Yields:
        One document dict per page with non-empty text. A page saved twice (after
        a redirect or a later crawl) gives one document, from its last record.
    """
    usable: dict[tuple[str, str], dict] = {}
    for number, line in enumerate(record_lines, start=1):
        if not line.strip():
            continue
        try:
            record = json.loads(line)
            missing = [name for name in REQUIRED_FIELDS if not record.get(name)]
            if missing:
                raise ValueError(f"missing {', '.join(missing)}")
            get_insurer(record["insurer_id"])
        except (json.JSONDecodeError, ValueError, KeyError, AttributeError) as error:
            report.invalid_records.append(f"line {number}: {error}")
            continue
        key = (record["insurer_id"], record.get("final_url") or record["source_url"])
        usable[key] = record

    for record in usable.values():
        insurer = get_insurer(record["insurer_id"])
        raw_path = base_dir / record["raw_path"]
        if not raw_path.is_file():
            report.missing_files.append(record["raw_path"])
            continue

        page = extract_page(raw_path.read_bytes(), insurer, record.get("content_type", ""))
        if not page.text:
            report.empty.append(record["source_url"])
            continue

        report.extracted += 1
        yield {
            "insurer_id": record["insurer_id"],
            "source_url": record["source_url"],
            "final_url": record.get("final_url") or record["source_url"],
            "raw_path": record["raw_path"],
            "title": page.title,
            "text": page.text,
        }


def format_report(report: ExtractionReport, out_path: Path) -> str:
    """Builds the summary printed at the end of a run.

    Args:
        report: The filled-in report.
        out_path: Where documents were written.

    Returns:
        Multi-line text for the terminal.
    """
    lines = [f"Extracted:       {report.extracted} -> {out_path}"]
    for label, items in (
        ("Missing files", report.missing_files),
        ("Empty text", report.empty),
        ("Invalid records", report.invalid_records),
    ):
        lines.append(f"{label + ':':<16} {len(items)}")
        lines.extend(f"  {item}" for item in items)
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    """Runs the extractor from the command line.

    Args:
        argv: Arguments without the program name; defaults to ``sys.argv[1:]``.

    Returns:
        0 when the batch ran (even with skipped records), 1 if the records
        file is missing.
    """
    parser = argparse.ArgumentParser(description="Extract title and text from saved HTML pages.")
    parser.add_argument("--records", type=Path, default=DEFAULT_RECORDS,
                        help=f"crawl records JSONL (default: {DEFAULT_RECORDS})")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT,
                        help=f"output JSONL, overwritten each run (default: {DEFAULT_OUT})")
    parser.add_argument("--base-dir", type=Path, default=Path("."),
                        help="folder that raw_path values are relative to (default: current folder)")
    args = parser.parse_args(argv)

    if not args.records.is_file():
        print(f"Records file not found: {args.records}. Run the fetch spider with "
              f"-O {args.records} first.", file=sys.stderr)
        return 1

    report = ExtractionReport()
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.records.open(encoding="utf-8") as records, args.out.open("w", encoding="utf-8") as out:
        for document in extract_documents(records, args.base_dir, report):
            out.write(json.dumps(document, ensure_ascii=False) + "\n")
    print(format_report(report, args.out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
