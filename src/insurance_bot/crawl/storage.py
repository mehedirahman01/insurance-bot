"""Saving fetched HTML and building metadata records.

Shared by the one-page spider and the batch fetch spider, so both write
files and records the same way.
"""

import hashlib
import json
from collections.abc import Iterable
from pathlib import Path

RAW_ROOT = Path("data/raw")


def raw_path_for(url: str, raw_dir: Path) -> Path:
    """Builds a stable file path for a URL.

    The same URL always gives the same file name, so re-running a crawl
    overwrites the old copy instead of piling up duplicates.

    Args:
        url: The page URL.
        raw_dir: Folder where raw HTML files are stored, e.g. ``data/raw/tk``.

    Returns:
        Path like ``data/raw/tk/3f9a1c2b4d5e6f70.html``.
    """
    url_hash = hashlib.sha256(url.encode("utf-8")).hexdigest()[:16]
    return raw_dir / f"{url_hash}.html"


def build_record(
    insurer_id: str,
    source_url: str,
    final_url: str,
    http_status: int,
    content_type: str,
    raw_path: Path,
) -> dict:
    """Builds the metadata record for one saved page.

    Args:
        insurer_id: Short id of the insurer, e.g. ``"tk"``.
        source_url: The URL we asked for.
        final_url: The URL we ended up at after any redirects.
        http_status: HTTP status code, e.g. ``200``.
        content_type: Value of the Content-Type header.
        raw_path: Where the raw HTML was saved.

    Returns:
        A dict that can be written as one JSON line.
    """
    return {
        "insurer_id": insurer_id,
        "source_url": source_url,
        "final_url": final_url,
        "http_status": http_status,
        "content_type": content_type,
        "raw_path": raw_path.as_posix(),  # Path is not JSON, a string is
    }


def is_html(content_type: str) -> bool:
    """Checks whether a Content-Type header describes an HTML page.

    Args:
        content_type: e.g. ``"text/html;charset=UTF-8"``.

    Returns:
        True for ``text/html`` and ``application/xhtml+xml``.
    """
    media_type = content_type.split(";", 1)[0].strip().lower()
    return media_type in {"text/html", "application/xhtml+xml"}


def save_html_response(response, insurer_id: str, raw_root: Path = RAW_ROOT) -> dict:
    """Writes a response's raw bytes to disk and returns its metadata record.

    Args:
        response: A Scrapy response (anything with ``url``, ``status``,
            ``headers``, ``body`` and ``request``).
        insurer_id: Short id of the insurer; files go under ``raw_root/insurer_id``.
        raw_root: Base folder for raw files.

    Returns:
        The record from ``build_record``.

    Raises:
        OSError: If the file cannot be written.
    """
    final_url = response.url
    raw_path = raw_path_for(final_url, raw_root / insurer_id)
    raw_path.parent.mkdir(parents=True, exist_ok=True)
    raw_path.write_bytes(response.body)  # bytes, exactly as received
    return build_record(
        insurer_id=insurer_id,
        source_url=requested_url(response),
        final_url=final_url,
        http_status=response.status,
        content_type=response.headers.get("Content-Type", b"").decode("latin-1"),
        raw_path=raw_path,
    )


def requested_url(response) -> str:
    """Returns the URL originally requested, before any redirects.

    Args:
        response: A Scrapy response.

    Returns:
        The first URL in Scrapy's redirect chain, or the response URL.
    """
    request = getattr(response, "request", None)
    meta = request.meta if request is not None else {}
    redirect_urls = meta.get("redirect_urls") or [response.url]
    return redirect_urls[0]


def page_urls_from_jsonl(lines: Iterable[str]) -> list[str]:
    """Reads ``page_url`` values from discovery output, one JSON object per line.

    Args:
        lines: Lines of a JSONL file written by the sitemap spider with ``-O``.

    Returns:
        Unique page URLs in file order. Blank lines are ignored.

    Raises:
        ValueError: If a line is not JSON or has no ``page_url``. The message
            names the line number.
    """
    urls = []
    for number, line in enumerate(lines, start=1):
        if not line.strip():
            continue
        try:
            url = json.loads(line)["page_url"]
        except (json.JSONDecodeError, KeyError, TypeError):
            raise ValueError(
                f"Line {number} is not a discovery record with a 'page_url'. "
                "Create the file with the sitemap spider and -O data/discovered.jsonl"
            ) from None
        urls.append(url)
    return list(dict.fromkeys(urls))


class CrawlLog:
    """Crawl progress on disk, so a crawl can stop and continue in batches.

    Two append-only JSONL files are used. ``records`` gets one metadata record
    per saved page, the same format the extract command reads. ``problems`` gets
    one line per skipped or failed request. Each line is written as soon as it
    is known, so an interrupted crawl loses nothing that was saved.

    Args:
        records: Path of the records file, e.g. ``data/records.jsonl``.
    """

    MAX_ATTEMPTS = 3  # failures (not skips) are retried in this many runs

    def __init__(self, records: Path):
        self.records = records
        self.problems = problems_path(records)

    def finished_urls(self) -> set[str]:
        """Returns URLs that need no further request: saved, skipped or failed too often."""
        done = {record["source_url"] for record in read_jsonl(self.records)}
        failures: dict[str, int] = {}
        for problem in read_jsonl(self.problems):
            if problem["outcome"] == "skipped":
                done.add(problem["url"])
            else:
                failures[problem["url"]] = failures.get(problem["url"], 0) + 1
        return done | {url for url, count in failures.items() if count >= self.MAX_ATTEMPTS}

    def saved_pages(self) -> set[str]:
        """Returns the final URLs (after redirects) of all saved pages."""
        return {record["final_url"] for record in read_jsonl(self.records)}

    def add_saved(self, record: dict) -> None:
        """Appends the record of a page whose HTML has been stored."""
        _append_jsonl(self.records, record)

    def add_problem(self, url: str, outcome: str, reason: str) -> None:
        """Appends a ``"skipped"`` or ``"failed"`` request and why."""
        _append_jsonl(self.problems, {"url": url, "outcome": outcome, "reason": reason})


def problems_path(records: Path) -> Path:
    """Returns the problems file that belongs to a records file."""
    return records.with_name(f"{records.stem}-problems.jsonl")


def read_jsonl(path: Path) -> list[dict]:
    """Reads a JSONL file.

    Args:
        path: The file; a missing file counts as empty.

    Returns:
        One dict per non-blank line. A line cut off by a crash is ignored.
    """
    if not path.is_file():
        return []
    rows = []
    with path.open(encoding="utf-8") as lines:
        for line in lines:
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return rows


def _append_jsonl(path: Path, row: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as out:
        out.write(json.dumps(row, ensure_ascii=False) + "\n")
