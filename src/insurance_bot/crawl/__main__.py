"""Command line for choosing what to crawl and reporting how far the crawl got.

Run from the project root:

    python -m insurance_bot.crawl select --insurer tk   # sitemap URLs -> pages to crawl
    python -m insurance_bot.crawl status --insurer tk   # discovered, fetched, indexed, ...

``select`` reads the sitemap spider's output and keeps the sections configured in
``insurers.py``. ``status`` compares the files of each stage with the database.
Neither makes web requests.
"""

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

import psycopg

from insurance_bot.config import database_url, load_env_file, redact_secrets
from insurance_bot.crawl.scope import Selection, select_urls
from insurance_bot.crawl.storage import page_urls_from_jsonl, problems_path, read_jsonl
from insurance_bot.index import db
from insurance_bot.insurers import INSURERS, get_insurer

SITEMAP_FILE = Path("data/sitemap_urls.jsonl")
SELECTED_FILE = Path("data/discovered.jsonl")
RECORDS_FILE = Path("data/records.jsonl")
DOCUMENTS_FILE = Path("data/extracted/documents.jsonl")
REDIRECT = "redirects to another page"


def read_selection(sitemap_file: Path, insurer_id: str) -> Selection:
    """Reads the sitemap spider's output and applies the insurer's crawl rules.

    Args:
        sitemap_file: JSONL with one ``page_url`` per line.
        insurer_id: The insurer, e.g. ``"tk"``.

    Returns:
        The URLs to crawl and the URLs left out.

    Raises:
        FileNotFoundError: If the file does not exist yet.
        ValueError: If it is not a discovery file.
    """
    if not sitemap_file.is_file():
        raise FileNotFoundError(f"{sitemap_file} not found. Run the sitemap spider with "
                                f"-a limit=100000 -O {sitemap_file} first.")
    with sitemap_file.open(encoding="utf-8") as lines:
        return select_urls(page_urls_from_jsonl(lines), get_insurer(insurer_id))


def page_statuses(selected: dict[str, str], records: list[dict], problems: list[dict],
                  extracted: set[str], indexed: set[str]) -> dict[str, str]:
    """Works out how far each selected page got.

    Args:
        selected: URL to section, from ``read_selection``.
        records: Crawl records of saved pages.
        problems: Skipped and failed requests.
        extracted: Final URLs of pages that gave text.
        indexed: Final URLs with passages in the database.

    Returns:
        URL to ``"indexed"``, ``"not indexed"`` (not loaded yet, or
        only link lists), ``"no text extracted"``,
        ``"redirects to another page"``, ``"skipped: <reason>"``,
        ``"fetch failed: <reason>"`` or ``"pending"``.
    """
    final_urls = {record["source_url"]: record["final_url"] for record in records}
    reasons = {p["url"]: (p["outcome"], p["reason"].split(" ")[0]) for p in problems}
    statuses = {}
    for url in selected:
        final = final_urls.get(url)
        if final is None:
            outcome, reason = reasons.get(url, ("", ""))
            if reason == "redirects_to_known_page":
                statuses[url] = REDIRECT
                continue
            statuses[url] = {"skipped": f"skipped: {reason}",
                             "failed": f"fetch failed: {reason}"}.get(outcome, "pending")
        elif final in indexed:
            statuses[url] = "indexed" if final == url or final not in selected \
                else REDIRECT
        elif final in extracted:
            statuses[url] = "not indexed"
        else:
            statuses[url] = "no text extracted"
    return statuses


def format_status(selection: Selection, statuses: dict[str, str], passages: int) -> str:
    """Builds the coverage report.

    Args:
        selection: From ``read_selection``.
        statuses: From ``page_statuses``.
        passages: Number of passages in the database.

    Returns:
        Multi-line text: totals, then pages per section, then pages left out.
    """
    total = len(selection.selected) + len(selection.skipped)
    lines = [f"Discovered: {total} URLs. Selected: {len(selection.selected)}. "
             f"Left out: {len(selection.skipped)}. Passages indexed: {passages}.", "",
             "Selected pages:"]
    for status, count in Counter(statuses.values()).most_common():
        lines.append(f"  {count:>5}  {status}")
    lines += ["", "Indexed per section, not counting redirects:"]
    per_section = Counter(section for url, section in selection.selected.items()
                          if statuses.get(url) != REDIRECT)
    done = Counter(selection.selected[url] for url, status in statuses.items() if status == "indexed")
    for section, count in per_section.items():
        lines.append(f"  {done[section]:>5} of {count:<5} {section}")
    lines += ["", "Left out:"]
    for reason, count in Counter(selection.skipped.values()).most_common():
        lines.append(f"  {count:>5}  {reason}")
    return "\n".join(lines)


def run_select(args: argparse.Namespace) -> int:
    """Writes the pages to crawl; returns the exit code."""
    selection = read_selection(args.sitemap_file, args.insurer)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("w", encoding="utf-8") as out:
        for url, section in selection.selected.items():
            out.write(json.dumps({"insurer_id": args.insurer, "page_url": url, "section": section},
                                 ensure_ascii=False) + "\n")
    print(format_status(selection, {}, 0).split("\n\n")[0].split(" Passages")[0])
    for section, count in Counter(selection.selected.values()).items():
        print(f"  {count:>5}  {section}")
    print(f"Wrote {args.out}")
    return 0


def run_status(args: argparse.Namespace) -> int:
    """Prints the coverage report; returns the exit code."""
    selection = read_selection(args.sitemap_file, args.insurer)
    load_env_file()
    with db.connect(database_url()) as conn:
        indexed = {row[0] for row in conn.execute(
            "SELECT DISTINCT final_url FROM passages WHERE insurer_id = %s", (args.insurer,))}
        passages = db.count_passages(conn, args.insurer)
    extracted = {document["final_url"] for document in read_jsonl(DOCUMENTS_FILE)}
    statuses = page_statuses(selection.selected, read_jsonl(RECORDS_FILE),
                             read_jsonl(problems_path(RECORDS_FILE)), extracted, indexed)
    print(format_status(selection, statuses, passages))
    if args.list:
        for url, status in statuses.items():
            if status == args.list or status.startswith(args.list + ":"):
                print(f"{status}  {url}")
    return 0


def main(argv: list[str] | None = None) -> int:
    """Runs one subcommand.

    Args:
        argv: Arguments without the program name; defaults to ``sys.argv[1:]``.

    Returns:
        0 on success, 1 if a file is missing or the database can't be read.
    """
    parser = argparse.ArgumentParser(prog="python -m insurance_bot.crawl",
                                     description="Choose pages to crawl and report coverage.")
    commands = parser.add_subparsers(dest="command", required=True)
    for name, text in (("select", "choose member pages from the sitemap URLs"),
                       ("status", "report discovered, fetched, indexed and skipped pages")):
        command = commands.add_parser(name, help=text)
        command.add_argument("--insurer", default="tk", choices=sorted(INSURERS))
        command.add_argument("--sitemap-file", type=Path, default=SITEMAP_FILE)
        if name == "select":
            command.add_argument("--out", type=Path, default=SELECTED_FILE)
        else:
            command.add_argument("--list", metavar="STATUS",
                                 help='also list pages, e.g. --list pending or --list "fetch failed"')
    args = parser.parse_args(argv)
    try:
        return run_select(args) if args.command == "select" else run_status(args)
    except (FileNotFoundError, ValueError, RuntimeError, psycopg.Error) as error:
        print(redact_secrets(str(error)), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
