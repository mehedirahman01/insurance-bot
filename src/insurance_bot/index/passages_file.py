"""Reading and checking passages.jsonl before it goes into the database (no database here)."""

import json
from collections.abc import Iterable
from dataclasses import dataclass, field

REQUIRED_FIELDS = (
    "chunk_id", "insurer_id", "source_url", "final_url", "title", "heading",
    "heading_path", "chunk_index", "text", "content_hash",
)


@dataclass(frozen=True)
class DocumentBatch:
    """All passages of one document, as found in this import.

    Attributes:
        insurer_id: e.g. ``"tk"``.
        final_url: The document's URL after redirects; with ``insurer_id``
            it identifies the document.
        passages: Its passages, ordered by ``chunk_index``.
    """

    insurer_id: str
    final_url: str
    passages: tuple[dict, ...]


@dataclass
class ReadReport:
    """Problems found while reading the file.

    Attributes:
        invalid_lines: ``"line N: reason"`` for lines that were skipped.
        invalid_documents: ``"URL: reason"`` for documents skipped as a whole.
    """

    invalid_lines: list[str] = field(default_factory=list)
    invalid_documents: list[str] = field(default_factory=list)


def validate_passage(passage: object) -> str | None:
    """Checks one passage record.

    Args:
        passage: A parsed JSON value.

    Returns:
        None if it is valid, otherwise a short reason.
    """
    if not isinstance(passage, dict):
        return "not a JSON object"
    missing = [name for name in REQUIRED_FIELDS if name not in passage]
    if missing:
        return f"missing {', '.join(missing)}"
    for name in ("chunk_id", "insurer_id", "final_url", "text", "content_hash"):
        if not isinstance(passage[name], str) or not passage[name].strip():
            return f"{name} must be a non-empty string"
    if not isinstance(passage["chunk_index"], int) or passage["chunk_index"] < 0:
        return "chunk_index must be a whole number >= 0"
    if not isinstance(passage["heading_path"], list) or not all(
        isinstance(h, str) for h in passage["heading_path"]
    ):
        return "heading_path must be a list of strings"
    return None


def read_documents(lines: Iterable[str], report: ReadReport) -> list[DocumentBatch]:
    """Groups valid passages by document, keeping documents in file order.

    A document whose passages repeat a ``chunk_id`` or ``chunk_index`` is
    skipped entirely, so a broken document never half-replaces a good one.

    Args:
        lines: Lines of ``passages.jsonl``.
        report: Collects skipped lines and documents.

    Returns:
        One batch per document.
    """
    grouped: dict[tuple[str, str], list[dict]] = {}
    for number, line in enumerate(lines, start=1):
        if not line.strip():
            continue
        try:
            passage = json.loads(line)
        except json.JSONDecodeError as error:
            report.invalid_lines.append(f"line {number}: not JSON ({error.msg})")
            continue
        problem = validate_passage(passage)
        if problem:
            report.invalid_lines.append(f"line {number}: {problem}")
            continue
        grouped.setdefault((passage["insurer_id"], passage["final_url"]), []).append(passage)

    batches = []
    for (insurer_id, final_url), passages in grouped.items():
        ids = [p["chunk_id"] for p in passages]
        indexes = [p["chunk_index"] for p in passages]
        if len(set(ids)) != len(ids) or len(set(indexes)) != len(indexes):
            report.invalid_documents.append(f"{final_url}: repeated chunk_id or chunk_index")
            continue
        passages.sort(key=lambda p: p["chunk_index"])
        batches.append(DocumentBatch(insurer_id, final_url, tuple(passages)))
    return batches


def headings_text(passage: dict) -> str:
    """Joins a passage's heading path into one searchable string.

    Args:
        passage: A valid passage.

    Returns:
        The headings from top to bottom, separated by `` / ``.
    """
    path = [h for h in passage["heading_path"] if h]
    if passage["heading"] and passage["heading"] not in path:
        path.append(passage["heading"])
    return " / ".join(path)
