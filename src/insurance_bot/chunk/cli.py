"""Command line: split extracted documents into heading-aware passages, offline.

Run it from the project root:

    python -m insurance_bot.chunk.cli
    python -m insurance_bot.chunk.cli --documents data/extracted/documents.jsonl \\
        --out data/chunks/passages.jsonl --max-chars 1200
"""

import argparse
import json
import sys
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from pathlib import Path

from insurance_bot.chunk.passages import DEFAULT_MAX_CHARS, chunk_document
from insurance_bot.insurers import INSURERS

DEFAULT_DOCUMENTS = Path("data/extracted/documents.jsonl")
DEFAULT_OUT = Path("data/chunks/passages.jsonl")
REQUIRED_FIELDS = ("insurer_id", "source_url", "text")


@dataclass
class ChunkReport:
    """What happened to each document in one run.

    Attributes:
        per_document: ``(title or URL, passage count)`` in input order.
        no_passages: URLs of documents that produced no passages.
        invalid_records: ``"line N: reason"`` for lines we could not use.
    """

    per_document: list[tuple[str, int]] = field(default_factory=list)
    no_passages: list[str] = field(default_factory=list)
    invalid_records: list[str] = field(default_factory=list)


def chunk_documents(
    document_lines: Iterable[str], max_chars: int, report: ChunkReport
) -> Iterator[dict]:
    """Chunks every document in a JSONL stream, recording problems.

    Args:
        document_lines: Lines of ``documents.jsonl``.
        max_chars: Soft size limit per passage.
        report: Filled in as documents are processed.

    Yields:
        Passage dicts, document by document, in order.
    """
    for number, line in enumerate(document_lines, start=1):
        if not line.strip():
            continue
        try:
            document = json.loads(line)
            missing = [name for name in REQUIRED_FIELDS if not document.get(name)]
            if missing:
                raise ValueError(f"missing {', '.join(missing)}")
        except (json.JSONDecodeError, ValueError, AttributeError) as error:
            report.invalid_records.append(f"line {number}: {error}")
            continue
        insurer = INSURERS.get(document["insurer_id"])
        skip_headings = insurer.skip_headings if insurer else frozenset()
        passages = chunk_document(document, max_chars, skip_headings)
        report.per_document.append((document.get("title") or document["source_url"], len(passages)))
        if not passages:
            report.no_passages.append(document["source_url"])
        yield from passages


def format_report(report: ChunkReport, out_path: Path) -> str:
    """Builds the summary printed at the end of a run.

    Args:
        report: The filled-in report.
        out_path: Where passages were written.

    Returns:
        Multi-line text for the terminal.
    """
    total = sum(count for _, count in report.per_document)
    lines = [f"Passages: {total} from {len(report.per_document)} documents -> {out_path}"]
    lines.extend(f"  {count:>3}  {name}" for name, count in report.per_document)
    lines.append(f"No passages:     {len(report.no_passages)}")
    lines.extend(f"  {url}" for url in report.no_passages)
    lines.append(f"Invalid records: {len(report.invalid_records)}")
    lines.extend(f"  {item}" for item in report.invalid_records)
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    """Runs the chunker from the command line.

    Args:
        argv: Arguments without the program name; defaults to ``sys.argv[1:]``.

    Returns:
        0 when the batch ran, 1 if the input is missing or arguments are invalid.
    """
    parser = argparse.ArgumentParser(description="Split extracted documents into passages.")
    parser.add_argument("--documents", type=Path, default=DEFAULT_DOCUMENTS,
                        help=f"extracted documents JSONL (default: {DEFAULT_DOCUMENTS})")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT,
                        help=f"output JSONL, overwritten each run (default: {DEFAULT_OUT})")
    parser.add_argument("--max-chars", type=int, default=DEFAULT_MAX_CHARS,
                        help=f"soft size limit per passage (default: {DEFAULT_MAX_CHARS})")
    args = parser.parse_args(argv)

    if args.max_chars < 200:
        print("--max-chars must be at least 200.", file=sys.stderr)
        return 1
    if not args.documents.is_file():
        print(f"Documents file not found: {args.documents}. "
              "Run python -m insurance_bot.extract.cli first.", file=sys.stderr)
        return 1

    report = ChunkReport()
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.documents.open(encoding="utf-8") as documents, \
            args.out.open("w", encoding="utf-8", newline="\n") as out:
        for passage in chunk_documents(documents, args.max_chars, report):
            out.write(json.dumps(passage, ensure_ascii=False) + "\n")
    print(format_report(report, args.out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
