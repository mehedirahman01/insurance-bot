"""Bilingual retrieval benchmark: where does the expected passage rank?

Compares four methods on the same indexed passages, filtered to one
insurer, keeping the top ``top_k`` results (default 5):

  en_vector             original English question, E5 vector search
  de_keyword            fixed German rewrite, PostgreSQL German full-text search
  de_vector             fixed German rewrite, E5 vector search
  en_rewrite_de_vector  German query written by Claude from the English
                        question alone, E5 vector search (skip: --skip-rewrite)

The German rewrites are only for retrieval. The chatbot must still answer
in the user's original language.

Run from the project root (PostgreSQL running, passages loaded and embedded):

    python -m insurance_bot.eval.retrieval benchmarks/tk_bilingual_retrieval.json
"""

import argparse
import json
import sys
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path

from insurance_bot.config import database_url, load_env_file
from insurance_bot.index import db
from insurance_bot.eval.rewrite import DEFAULT_REWRITE_MODEL, Rewriter
from insurance_bot.index.embeddings import DEFAULT_MODEL_ID, Embedder

METHODS = (
    ("en_vector", "question_en", "vector"),
    ("de_keyword", "question_de", "keyword"),
    ("de_vector", "question_de", "vector"),
)
# Same search as de_vector, but the German query is generated from question_en.
REWRITE_METHOD = ("en_rewrite_de_vector", "question_en", "vector")
CASE_FIELDS = ("id", "question_en", "question_de", "expected")
EXPECTED_FIELDS = ("heading", "final_url")
DEFAULT_OUT_DIR = Path("data/eval")


@dataclass(frozen=True)
class MethodResult:
    """How one method did on one case.

    Attributes:
        case_id: The benchmark case.
        method: e.g. ``"en_vector"``.
        query: The exact text that was searched.
        rank: 1-based rank of the expected passage, or None for a miss.
        top_heading: Heading of the first result ("" if there were none).
        top_url: URL of the first result.
        result_headings: Headings of all returned results, best first.
    """

    case_id: str
    method: str
    query: str
    rank: int | None
    top_heading: str
    top_url: str
    result_headings: tuple[str, ...]


def load_benchmark(path: Path) -> dict:
    """Reads and checks a benchmark file.

    Args:
        path: JSON file like ``benchmarks/tk_bilingual_retrieval.json``.

    Returns:
        The parsed benchmark.

    Raises:
        ValueError: If required fields are missing or case IDs repeat.
    """
    benchmark = json.loads(path.read_text(encoding="utf-8"))
    for name in ("name", "status", "insurer_id", "cases"):
        if name not in benchmark:
            raise ValueError(f"{path}: missing '{name}'")
    seen = set()
    for number, case in enumerate(benchmark["cases"], start=1):
        missing = [f for f in CASE_FIELDS if not case.get(f)]
        missing += [f"expected.{f}" for f in EXPECTED_FIELDS if not case.get("expected", {}).get(f)]
        if missing:
            raise ValueError(f"{path}: case {number} is missing {', '.join(missing)}")
        if case["id"] in seen:
            raise ValueError(f"{path}: case id '{case['id']}' is used twice")
        seen.add(case["id"])
    return benchmark


def rank_of_expected(results: list[dict], expected: dict) -> int | None:
    """Finds the expected passage in a result list by URL and heading.

    Args:
        results: Search results, best first, each with ``final_url`` and ``heading``.
        expected: The case's ``expected`` dict.

    Returns:
        The 1-based rank, or None if it is not in the list (a miss).
    """
    for position, row in enumerate(results, start=1):
        if row["final_url"] == expected["final_url"] and row["heading"] == expected["heading"]:
            return position
    return None


def score_case(case: dict, method: str, query: str, results: list[dict]) -> MethodResult:
    """Records the outcome of one method on one case.

    Args:
        case: A benchmark case.
        method: Method name.
        query: The text that was searched.
        results: The method's results, best first (already cut to top_k).

    Returns:
        The rank and the actual top result.
    """
    top = results[0] if results else {"heading": "", "final_url": ""}
    return MethodResult(
        case_id=case["id"], method=method, query=query,
        rank=rank_of_expected(results, case["expected"]),
        top_heading=top["heading"], top_url=top["final_url"],
        result_headings=tuple(r["heading"] for r in results),
    )


def summarize(results: list[MethodResult]) -> dict[str, dict[str, int]]:
    """Counts top-1 and top-k hits per method.

    Args:
        results: Every method's result on every case.

    Returns:
        ``{method: {"cases": n, "top1": n, "topk": n}}`` in method order.
    """
    summary: dict[str, dict[str, int]] = {}
    for result in results:
        counts = summary.setdefault(result.method, {"cases": 0, "top1": 0, "topk": 0})
        counts["cases"] += 1
        counts["top1"] += result.rank == 1
        counts["topk"] += result.rank is not None
    return summary


def format_report(benchmark: dict, results: list[MethodResult], top_k: int) -> str:
    """Builds the terminal report: one block per case, then the summary.

    Args:
        benchmark: The benchmark that was run.
        results: All method results.
        top_k: How many results counted.

    Returns:
        Multi-line text.
    """
    width = max([11] + [len(r.method) + 1 for r in results])
    lines = [f"{benchmark['name']} v{benchmark.get('version', '?')} ({benchmark['status']}), "
             f"insurer={benchmark['insurer_id']}, top {top_k}", ""]
    by_case: dict[str, list[MethodResult]] = {}
    for result in results:
        by_case.setdefault(result.case_id, []).append(result)
    for case in benchmark["cases"]:
        lines.append(f"[{case['id']}] expected: {case['expected']['heading']}")
        for result in by_case.get(case["id"], []):
            if result.method == REWRITE_METHOD[0]:
                lines.append(f"  {'':<{width}} German rewrite: {result.query}")
            if result.rank:
                lines.append(f"  {result.method:<{width}} rank {result.rank}")
            else:
                top = result.top_heading or "(no results)"
                lines.append(f"  {result.method:<{width}} MISS     top result: {top}")
        lines.append("")
    lines.append(f"Summary ({len(benchmark['cases'])} cases):")
    for method, counts in summarize(results).items():
        lines.append(f"  {method:<{width}} top-1 {counts['top1']}/{counts['cases']}   "
                     f"top-{top_k} {counts['topk']}/{counts['cases']}")
    return "\n".join(lines)


def missing_references(conn, benchmark: dict) -> list[str]:
    """Lists expected passages that are not in the database.

    Args:
        conn: An open connection.
        benchmark: The benchmark.

    Returns:
        Case IDs whose expected heading and URL match no stored passage.
    """
    missing = []
    for case in benchmark["cases"]:
        row = conn.execute(
            "SELECT 1 FROM passages WHERE insurer_id = %s AND final_url = %s AND heading = %s",
            (benchmark["insurer_id"], case["expected"]["final_url"], case["expected"]["heading"]),
        ).fetchone()
        if row is None:
            missing.append(case["id"])
    return missing


def run_benchmark(conn, benchmark: dict, embedder: Embedder, top_k: int,
                  rewriter: Rewriter | None = None) -> list[MethodResult]:
    """Runs every method on every case.

    Args:
        conn: An open connection.
        benchmark: The benchmark.
        embedder: E5 (or a test stand-in) for the vector methods.
        top_k: Results kept per search.
        rewriter: Turns the English question into a German query for
            ``en_rewrite_de_vector``. It gets only ``question_en``. None skips
            that method.

    Returns:
        Results in case order, then method order.
    """
    from insurance_bot.index.__main__ import search_rows

    results = []
    for case in benchmark["cases"]:
        for method, field, mode in METHODS:
            rows, _ = search_rows(conn, case[field], benchmark["insurer_id"], top_k, mode, embedder)
            results.append(score_case(case, method, case[field], rows))
        if rewriter is not None:
            method, field, mode = REWRITE_METHOD
            query = rewriter(case[field])
            rows, _ = search_rows(conn, query, benchmark["insurer_id"], top_k, mode, embedder)
            results.append(score_case(case, method, query, rows))
    return results


def main(argv: list[str] | None = None, embedder_factory=None, rewriter_factory=None) -> int:
    """Runs the benchmark from the command line.

    Args:
        argv: Arguments without the program name.
        embedder_factory: Builds the embedder from a model ID (tests pass a fake).
        rewriter_factory: Builds the rewriter from a Claude model ID (tests pass a fake).

    Returns:
        0 on success, 1 on a setup problem (draft benchmark, missing references,
        no database, stale embeddings).
    """
    parser = argparse.ArgumentParser(prog="python -m insurance_bot.eval.retrieval",
                                     description="Bilingual retrieval benchmark.")
    parser.add_argument("benchmark", type=Path, help="benchmark JSON file")
    parser.add_argument("--top", type=int, default=None, help="results that count (default: from file, 5)")
    parser.add_argument("--model", default=DEFAULT_MODEL_ID, help=f"embedding model (default: {DEFAULT_MODEL_ID})")
    parser.add_argument("--out", type=Path, default=None,
                        help="where to save results JSON (default: data/eval/<name>-<timestamp>.json)")
    parser.add_argument("--allow-draft", action="store_true",
                        help="run a benchmark whose status is still 'draft' (results marked as draft)")
    parser.add_argument("--rewrite-model", default=DEFAULT_REWRITE_MODEL,
                        help=f"Claude model for en_rewrite_de_vector (default: {DEFAULT_REWRITE_MODEL})")
    parser.add_argument("--skip-rewrite", action="store_true",
                        help="run only the three methods that need no LLM")
    args = parser.parse_args(argv)

    if embedder_factory is None:
        from insurance_bot.index.__main__ import make_embedder as embedder_factory
    if rewriter_factory is None:
        from insurance_bot.eval.rewrite import make_claude_rewriter as rewriter_factory

    try:
        benchmark = load_benchmark(args.benchmark)
    except (OSError, ValueError) as error:
        print(error, file=sys.stderr)
        return 1
    if benchmark["status"] != "reviewed" and not args.allow_draft:
        print(f"{args.benchmark} has status '{benchmark['status']}'. Review the questions and "
              "expected passages, then set \"status\": \"reviewed\" (or pass --allow-draft).",
              file=sys.stderr)
        return 1
    top_k = args.top or benchmark.get("top_k", 5)
    if top_k < 1:
        parser.error("--top must be at least 1")

    load_env_file()
    embedder = embedder_factory(args.model)
    try:
        rewriter = None if args.skip_rewrite else rewriter_factory(args.rewrite_model)
        from insurance_bot.index import vectors

        with db.connect(database_url()) as conn:
            missing = missing_references(conn, benchmark)
            if missing:
                print("Expected passages not found in the database for: " + ", ".join(missing)
                      + ". Run index load, or fix the references.", file=sys.stderr)
                return 1
            vectors.ensure_vector_schema(conn)
            status = vectors.embedding_status(conn, embedder.model_id, benchmark["insurer_id"])
            if status["fresh"] < status["passages"]:
                print(f"{status['passages'] - status['fresh']} passages have no fresh "
                      f"{embedder.model_id} embedding. Run: python -m insurance_bot.index embed",
                      file=sys.stderr)
                return 1
            results = run_benchmark(conn, benchmark, embedder, top_k, rewriter)
    except RuntimeError as error:
        print(error, file=sys.stderr)
        return 1

    print(format_report(benchmark, results, top_k))
    out = args.out or DEFAULT_OUT_DIR / (
        f"{benchmark['name']}-{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}.json"
    )
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({
        "benchmark": benchmark["name"], "version": benchmark.get("version"),
        "status": benchmark["status"], "insurer_id": benchmark["insurer_id"], "top_k": top_k,
        "model_id": embedder.model_id,
        "rewrite_model": None if args.skip_rewrite else args.rewrite_model,
        "passages": status["passages"],
        "summary": summarize(results), "results": [asdict(r) for r in results],
    }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"\nSaved results to {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
