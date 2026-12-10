"""Compares saved retrieval benchmark runs (``data/eval/*.json``).

Pure helpers for the analysis notebook: load the JSON files written by
``python -m insurance_bot.eval.retrieval`` and turn them into flat rows
for per-question ranks and top-1/top-k totals. No database, no network.
"""

import json
from collections.abc import Iterable
from pathlib import Path

RUN_FIELDS = ("benchmark", "top_k", "summary", "results")
RESULT_FIELDS = ("case_id", "method", "query", "rank", "top_heading")


def load_run(path: Path) -> dict:
    """Reads one saved benchmark run and labels it with its file name.

    Args:
        path: A results file such as ``data/eval/tk_bilingual_retrieval-20261210T021004Z.json``.

    Returns:
        The run, plus ``"run"`` (the file name without ``.json``).

    Raises:
        ValueError: If the file is not a benchmark results file. The message
            names the missing field.
    """
    run = json.loads(Path(path).read_text(encoding="utf-8"))
    missing = [name for name in RUN_FIELDS if name not in run]
    for number, result in enumerate(run.get("results", []), start=1):
        missing += [f"results[{number}].{name}" for name in RESULT_FIELDS if name not in result]
    if missing:
        raise ValueError(f"{path} is not a benchmark results file (missing {', '.join(missing)}).")
    return {**run, "run": Path(path).stem}


def load_runs(paths: Iterable[Path]) -> list[dict]:
    """Loads several runs, oldest first (the file names end in a UTC timestamp).

    Args:
        paths: Results files.

    Returns:
        The runs sorted by file name.

    Raises:
        ValueError: If any file is not a results file.
    """
    return [load_run(path) for path in sorted(paths, key=lambda p: Path(p).name)]


def rank_rows(runs: Iterable[dict]) -> list[dict]:
    """Flattens runs into one row per run, question and method.

    Args:
        runs: Runs from ``load_runs``.

    Returns:
        Rows with ``run``, ``case_id``, ``method``, ``query``, ``rank``
        (None for a miss), ``outcome`` (``"rank N"`` or ``"MISS"``) and
        ``top_heading`` (the actual first result, useful for misses).
    """
    rows = []
    for run in runs:
        for result in run["results"]:
            rank = result["rank"]
            rows.append({
                "run": run["run"], "case_id": result["case_id"], "method": result["method"],
                "query": result["query"], "rank": rank,
                "outcome": f"rank {rank}" if rank else "MISS",
                "top_heading": result["top_heading"],
            })
    return rows


def total_rows(runs: Iterable[dict]) -> list[dict]:
    """Counts top-1 and top-k hits per run and method from the per-question results.

    The counts are recomputed from ``results`` rather than copied from the
    saved ``summary``, and ``summary_matches`` says whether the two agree.

    Args:
        runs: Runs from ``load_runs``.

    Returns:
        Rows with ``run``, ``method``, ``cases``, ``top1``, ``topk``, ``top_k``
        and ``summary_matches``, in the order methods appear in each run.
    """
    rows = []
    for run in runs:
        counts: dict[str, dict[str, int]] = {}
        for result in run["results"]:
            method = counts.setdefault(result["method"], {"cases": 0, "top1": 0, "topk": 0})
            method["cases"] += 1
            method["top1"] += result["rank"] == 1
            method["topk"] += result["rank"] is not None
        for method, method_counts in counts.items():
            rows.append({
                "run": run["run"], "method": method, **method_counts, "top_k": run["top_k"],
                "summary_matches": run["summary"].get(method) == method_counts,
            })
    return rows
