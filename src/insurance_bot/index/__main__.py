"""Command line for loading passages into PostgreSQL and searching them.

Run from the project root (with PostgreSQL running, see README):

    python -m insurance_bot.index load
    python -m insurance_bot.index search "nahe Angehörige Pflegezeit" --insurer tk --limit 5
    python -m insurance_bot.index embed
    python -m insurance_bot.index search "Who counts as a close relative?" --insurer tk --mode vector
    python -m insurance_bot.index compare "question 1" "question 2" --insurer tk \
        --heading "Wer sind nahe Angehörige?"
"""

import argparse
import os
import sys
import textwrap
from pathlib import Path

from insurance_bot.config import database_url, load_env_file
from insurance_bot.index import db, vectors
from insurance_bot.index.embeddings import (
    DEFAULT_MODEL_ID,
    Embedder,
    OnnxE5Embedder,
    SentenceTransformerEmbedder,
)
from insurance_bot.index.hybrid import hybrid_search
from insurance_bot.index.passages_file import ReadReport, read_documents

DEFAULT_PASSAGES = Path("data/chunks/passages.jsonl")
EXCERPT_CHARS = 320
ONNX_VARIABLE = "INSURANCE_BOT_E5_ONNX_DIR"
MODES = ("keyword", "vector", "hybrid")


def make_embedder(model_id: str) -> Embedder:
    """Creates the embedding model (loaded lazily on first use).

    Args:
        model_id: Hugging Face model ID.

    Returns:
        An embedder. Where ``INSURANCE_BOT_E5_ONNX_DIR`` names a folder with the model's
        ONNX files, as in the Docker image, the default model runs without PyTorch.
    """
    folder = os.environ.get(ONNX_VARIABLE, "").strip()
    if folder and model_id == DEFAULT_MODEL_ID:
        return OnnxE5Embedder(Path(folder))
    return SentenceTransformerEmbedder(model_id)


def run_load(passages_path: Path, url: str) -> int:
    """Loads a passages file; prints per-document changes and the row count.

    Args:
        passages_path: The JSONL written by the chunk command.
        url: Database URL.

    Returns:
        Process exit code: 0 on success, 1 if the file is missing.
    """
    if not passages_path.is_file():
        print(f"Passages file not found: {passages_path}. "
              "Run python -m insurance_bot.chunk.cli first.", file=sys.stderr)
        return 1
    report = ReadReport()
    with passages_path.open(encoding="utf-8") as lines:
        documents = read_documents(lines, report)

    with db.connect(url) as conn:
        db.ensure_schema(conn)
        before = db.count_passages(conn)
        totals = {"inserted": 0, "updated": 0, "unchanged": 0, "deleted": 0}
        for document in documents:
            result = db.index_document(conn, document)
            for key in totals:
                totals[key] += getattr(result, key)
            print(f"  +{result.inserted} ~{result.updated} ={result.unchanged} "
                  f"-{result.deleted}  {result.final_url}")
        after = db.count_passages(conn)

    print(f"Documents: {len(documents)}  inserted {totals['inserted']}, "
          f"updated {totals['updated']}, unchanged {totals['unchanged']}, "
          f"deleted {totals['deleted']}")
    print(f"Rows in passages: {before} before, {after} after")
    print(f"Skipped lines: {len(report.invalid_lines)}  Skipped documents: {len(report.invalid_documents)}")
    for item in report.invalid_lines + report.invalid_documents:
        print(f"  {item}")
    return 0


def run_embed(url: str, embedder: Embedder, insurer_id: str | None, batch_size: int) -> int:
    """Embeds passages that have no fresh embedding for the model.

    Args:
        url: Database URL.
        embedder: The embedding model.
        insurer_id: Limit to one insurer, or None for all.
        batch_size: Passages per batch.

    Returns:
        Process exit code.
    """
    with db.connect(url) as conn:
        db.ensure_schema(conn)
        vectors.ensure_vector_schema(conn)
        before = vectors.embedding_status(conn, embedder.model_id, insurer_id)
        print(f"Model: {embedder.model_id}")
        print(f"Before: {before['passages']} passages, {before['fresh']} fresh, "
              f"{before['stale']} stale, {before['missing']} missing")
        embedded = 0
        for count in vectors.embed_pending(conn, embedder, insurer_id, batch_size):
            embedded += count
            print(f"  embedded {embedded}/{before['stale'] + before['missing']}")
        after = vectors.embedding_status(conn, embedder.model_id, insurer_id)
    print(f"Embedded {embedded}, skipped {before['fresh']} unchanged.")
    print(f"After:  {after['passages']} passages, {after['fresh']} fresh, "
          f"{after['stale']} stale, {after['missing']} missing")
    return 0


def run_search(
    query: str, insurer_id: str, limit: int, url: str, mode: str = "keyword",
    embedder: Embedder | None = None,
) -> int:
    """Searches one insurer's passages and prints ranked results.

    Args:
        query: Search words or a question.
        insurer_id: Insurer to search, e.g. ``"tk"``.
        limit: Maximum number of results.
        url: Database URL.
        mode: ``"keyword"`` (German full-text), ``"vector"`` (embeddings) or ``"hybrid"`` (both).
        embedder: Required for vector and hybrid mode.

    Returns:
        Process exit code (0, also when nothing is found).
    """
    with db.connect(url) as conn:
        results, detail = search_rows(conn, query, insurer_id, limit, mode, embedder)
    if not results:
        extra = f" ({detail})" if mode != "keyword" else ""
        print(f'No {insurer_id} passages match "{query}" ({mode} search){extra}.')
        return 0
    print(f'{len(results)} result(s) for "{query}" in {insurer_id} ({mode}, {detail}):\n')
    for number, row in enumerate(results, start=1):
        heading = row["heading"] or row["title"]
        print(f"{number}. {heading}  [score {row['rank']:.3f}]")
        print(textwrap.indent(textwrap.fill(shorten_excerpt(row["excerpt"]), 88), "   "))
        print(f"   {row['final_url']}\n")
    return 0


def search_rows(conn, query: str, insurer_id: str, limit: int, mode: str,
                embedder: Embedder | None) -> tuple[list[dict], str]:
    """Runs one search mode and describes how it matched.

    Args:
        conn: An open connection.
        query: Search text.
        insurer_id: Insurer to search.
        limit: Maximum number of results.
        mode: ``"keyword"``, ``"vector"`` or ``"hybrid"``.
        embedder: Required for vector and hybrid mode.

    Returns:
        ``(results, detail)`` where detail is e.g. ``"matching all words"``.
    """
    if mode == "keyword":
        results, matched = db.search(conn, query, insurer_id, limit)
        return results, f"matching {matched}"
    vectors.ensure_vector_schema(conn)
    status = vectors.embedding_status(conn, embedder.model_id, insurer_id)
    run = hybrid_search if mode == "hybrid" else vectors.vector_search
    results = run(conn, embedder, query, insurer_id, limit)
    detail = f"{embedder.model_id}, {status['fresh']} of {status['passages']} passages embedded"
    if status["fresh"] < status["passages"]:
        detail += f"; {status['passages'] - status['fresh']} left out until you run embed"
    return results, detail


def run_compare(queries: list[str], insurer_id: str, heading: str, top: int, url: str,
                embedder: Embedder) -> int:
    """Prints where a target heading ranks for each query in each search mode.

    Args:
        queries: Questions to try.
        insurer_id: Insurer to search.
        heading: Passage heading to look for.
        top: How many results count; anything lower is a miss.
        url: Database URL.
        embedder: The embedding model.

    Returns:
        Process exit code.
    """
    print(f'Rank of "{heading}" in the top {top} ({insurer_id}):\n')
    with db.connect(url) as conn:
        for query in queries:
            print(query)
            for mode in MODES:
                results, _ = search_rows(conn, query, insurer_id, top, mode, embedder)
                rank = vectors.rank_of_heading(results, heading)
                found = f"rank {rank}" if rank else "miss"
                best = results[0]["heading"] if results else "(no results)"
                print(f"  {mode:<8} {found:<8} top result: {best}")
            print()
    return 0


def shorten_excerpt(excerpt: str, max_chars: int = EXCERPT_CHARS) -> str:
    """Collapses whitespace and cuts an excerpt at a word boundary.

    Args:
        excerpt: Text from ``ts_headline`` (matches wrapped in ``**``) or passage text.
        max_chars: Maximum length before adding "…".

    Returns:
        A single-line excerpt.
    """
    excerpt = " ".join(excerpt.split())
    if len(excerpt) <= max_chars:
        return excerpt
    cut = excerpt.rfind(" ", 0, max_chars)
    return excerpt[: cut if cut > 0 else max_chars].rstrip() + " …"


def build_parser() -> argparse.ArgumentParser:
    """Defines the load, embed, search and compare subcommands."""
    parser = argparse.ArgumentParser(prog="python -m insurance_bot.index",
                                     description="Load, embed and search passages in PostgreSQL.")
    sub = parser.add_subparsers(dest="command", required=True)

    load = sub.add_parser("load", help="import passages.jsonl (safe to rerun)")
    load.add_argument("--passages", type=Path, default=DEFAULT_PASSAGES,
                      help=f"passages JSONL (default: {DEFAULT_PASSAGES})")

    embed = sub.add_parser("embed", help="embed passages without a fresh embedding")
    embed.add_argument("--model", default=DEFAULT_MODEL_ID, help=f"default: {DEFAULT_MODEL_ID}")
    embed.add_argument("--insurer", default=None, help="only this insurer (default: all)")
    embed.add_argument("--batch-size", type=int, default=16, help="passages per batch (default: 16)")

    find = sub.add_parser("search", help="search within one insurer")
    find.add_argument("query", help='e.g. "nahe Angehörige Pflegezeit"')
    find.add_argument("--insurer", required=True, help="insurer id, e.g. tk")
    find.add_argument("--limit", type=int, default=5, help="maximum results (default: 5)")
    find.add_argument("--mode", choices=MODES, default="keyword",
                      help="keyword (German full-text, default), vector (embeddings) or hybrid")
    find.add_argument("--model", default=DEFAULT_MODEL_ID, help="embedding model for vector and hybrid mode")

    compare = sub.add_parser("compare", help="rank of one heading in each search mode")
    compare.add_argument("queries", nargs="+", help="one or more questions")
    compare.add_argument("--insurer", required=True, help="insurer id, e.g. tk")
    compare.add_argument("--heading", required=True, help='e.g. "Wer sind nahe Angehörige?"')
    compare.add_argument("--top", type=int, default=5, help="results that count (default: 5)")
    compare.add_argument("--model", default=DEFAULT_MODEL_ID, help="embedding model")
    return parser


def main(argv: list[str] | None = None, embedder_factory=make_embedder) -> int:
    """Parses arguments and runs a subcommand.

    Args:
        argv: Arguments without the program name; defaults to ``sys.argv[1:]``.
        embedder_factory: Builds the embedder from a model ID (tests pass a fake).

    Returns:
        Process exit code.
    """
    parser = build_parser()
    args = parser.parse_args(argv)
    for name in ("limit", "top", "batch_size"):
        if getattr(args, name, 1) < 1:
            parser.error(f"--{name.replace('_', '-')} must be at least 1")

    load_env_file()
    try:
        url = database_url()
        if args.command == "load":
            return run_load(args.passages, url)
        if args.command == "embed":
            return run_embed(url, embedder_factory(args.model), args.insurer, args.batch_size)
        if args.command == "search":
            embedder = embedder_factory(args.model) if args.mode != "keyword" else None
            return run_search(args.query, args.insurer, args.limit, url, args.mode, embedder)
        return run_compare(args.queries, args.insurer, args.heading, args.top, url,
                           embedder_factory(args.model))
    except RuntimeError as error:
        print(error, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
