"""Answer-quality evaluation of the ask command.

Runs fixed questions through the same pipeline as ``ask``, saves what was
retrieved and answered, and creates a review file for manual scoring. Expected
facts and passage IDs never reach a model: the pipeline gets only the question.

Run from the project root (PostgreSQL running, passages loaded and embedded):

    python -m insurance_bot.eval.answers check     # expectations vs. the index, no API calls
    python -m insurance_bot.eval.answers run       # paid: one answer per question
    python -m insurance_bot.eval.answers report data/eval/answers/<run>.json

See ``docs/answer-evaluation.md`` for the review rubric.
"""

import argparse
import json
import sys
from collections.abc import Callable
from contextlib import closing
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path

import psycopg

from insurance_bot import llm
from insurance_bot.ask.__main__ import CALLS_PER_QUESTION, connect_database, make_ask, make_client
from insurance_bot.ask.answer import DEFAULT_ANSWER_MODEL, render_answer
from insurance_bot.ask.errors import AskError
from insurance_bot.ask.language import detect_language
from insurance_bot.ask.pipeline import AskResult
from insurance_bot.config import load_env_file, redact_secrets
from insurance_bot.eval.retrieval import load_benchmark
from insurance_bot.eval.rewrite import DEFAULT_REWRITE_MODEL
from insurance_bot.index.__main__ import make_embedder
from insurance_bot.index.embeddings import DEFAULT_MODEL_ID

DEFAULT_CASES = Path("benchmarks/tk_answer_quality.json")
# A subfolder, because the retrieval notebook reads every data/eval/*.json file.
DEFAULT_OUT_DIR = Path("data/eval/answers")
ANSWERED, INSUFFICIENT, ERROR = "answered", "insufficient_evidence", "error"
CLARIFY = "needs_clarification"
CITATION_SCORES = ("full", "partial", "none")
UNSCORED = "unscored"


def load_cases(path: Path) -> dict:
    """Reads the evaluation cases and fills in the shared question pairs.

    Args:
        path: JSON file like ``benchmarks/tk_answer_quality.json``.

    Returns:
        The parsed file. Every case has ``questions`` (``{"en": ..., "de": ...}``,
        one or both).

    Raises:
        ValueError: If a case is incomplete or its ID repeats.
    """
    data = json.loads(path.read_text(encoding="utf-8"))
    pairs = {}
    if data.get("question_pairs"):
        pairs = {c["id"]: {"en": c["question_en"], "de": c["question_de"]}
                 for c in load_benchmark(path.parent / data["question_pairs"])["cases"]}
    seen = set()
    for case in data["cases"]:
        case_id = case.get("id")
        if not case_id or case_id in seen:
            raise ValueError(f"{path}: missing or repeated case id '{case_id}'")
        seen.add(case_id)
        case.setdefault("questions", pairs.get(case_id))
        if not case["questions"]:
            raise ValueError(f"{path}: case '{case_id}' has no questions")
        if case.get("outcome") not in (ANSWERED, CLARIFY, INSUFFICIENT):
            raise ValueError(f"{path}: case '{case_id}' needs outcome {ANSWERED}, {CLARIFY} "
                             f"or {INSUFFICIENT}")
        if case["outcome"] != INSUFFICIENT and not (case.get("facts") and case.get("support")):
            raise ValueError(f"{path}: answerable case '{case_id}' needs facts and support")
    return data


def support_options(case: dict) -> list[list[dict]]:
    """Lists the evidence a case needs.

    Args:
        case: The case. An entry of its ``support`` is one passage, or a list of
            passages that state the same thing, of which one is enough.

    Returns:
        One list of interchangeable passages per required piece of evidence.
    """
    return [entry if isinstance(entry, list) else [entry] for entry in case.get("support", [])]


def index_problems(conn: psycopg.Connection, data: dict) -> list[str]:
    """Compares the cases' supporting passages with the index.

    Args:
        conn: An open connection.
        data: The cases from ``load_cases``.

    Returns:
        One line per passage that is missing or whose text has changed since
        the expectations were written; empty if everything matches.
    """
    stored = dict(conn.execute("SELECT chunk_id, content_hash FROM passages WHERE insurer_id = %s",
                               (data["insurer_id"],)).fetchall())
    problems = []
    for case in data["cases"]:
        for support in (option for options in support_options(case) for option in options):
            found = stored.get(support["chunk_id"])
            if found is None:
                problems.append(f"{case['id']}: {support['chunk_id']} is not in the index")
            elif found != support["content_hash"]:
                problems.append(f"{case['id']}: {support['chunk_id']} changed, recheck the expected facts")
    return problems


def run_question(ask: Callable[[str, str, str], AskResult], insurer_id: str, question: str) -> dict:
    """Asks one question and records the outcome.

    It receives no expectations, so they can't leak into a prompt.

    Args:
        ask: The pipeline from ``make_ask``.
        insurer_id: The insurer to search.
        question: The question, exactly as a user would type it.

    Returns:
        The detected language, outcome, search query, passages, statements
        and rendered answer, or ``error`` if a stage failed.
    """
    language = detect_language(question)
    record = {"question": question, "detected_language": language, "outcome": ERROR, "error": "",
              "search_query": "", "passages": [], "statements": [], "unresolved": "", "follow_up": "",
              "rendered": ""}
    if language is None:
        return {**record, "error": "Language detection abstained; ask would request --lang."}
    try:
        result = ask(question, insurer_id, language)
    except AskError as error:
        return {**record, "error": redact_secrets(str(error))}
    return {
        **record,
        "outcome": result.status,
        "search_query": result.search_query,
        "passages": [asdict(p) for p in result.passages],
        "statements": [{"text": s.text, "citations": [p.citation_id for p in s.passages]}
                       for s in result.statements],
        "unresolved": result.unresolved,
        "follow_up": result.follow_up,
        "rendered": render_answer(result.statements, result.unresolved, language, insurer_id.upper(),
                                  result.follow_up),
    }


def blank_review(case: dict, record: dict) -> dict:
    """Creates the manual scores for one result, all still unscored (null).

    Args:
        case: The case.
        record: The result from ``run_question``.

    Returns:
        A dict for the reviewer to fill in.
    """
    return {
        "facts": {text: None for text in case.get("facts", [])},
        "qualifications": {text: None for text in case.get("qualifications", [])},
        "wrong_claims": None,
        "citations": [None] * len(record["statements"]),
        "concise": None,
        "language_correct": None,  # only needed where the automatic check can't tell
        "notes": "",
    }


def found_support(case: dict, record: dict) -> bool | None:
    """Checks whether every required piece of evidence reached the answer model.

    Args:
        case: The case.
        record: The result.

    Returns:
        True or False, or None if the case has no supporting passage or the
        run failed.
    """
    if not case.get("support") or record["outcome"] == ERROR:
        return None
    retrieved = {p["chunk_id"] for p in record["passages"]}
    return all(any(s["chunk_id"] in retrieved for s in options) for options in support_options(case))


def language_ok(expected: str, record: dict) -> bool | None:
    """Checks the language of the text Claude wrote.

    Args:
        expected: ``"en"`` or ``"de"``, the language of the question.
        record: The result.

    Returns:
        True or False, or None if the run failed or the text is too short or
        mixed to tell (then the reviewer decides).
    """
    if record["outcome"] == ERROR:
        return None
    detected = detect_language(_written_text(record))
    return None if detected is None else detected == expected


def _written_text(record: dict) -> str:
    """Joins everything Claude wrote, without sources."""
    return " ".join([s["text"] for s in record["statements"]]
                    + [record["unresolved"], record.get("follow_up", "")])


def _tally(scores: list[bool | None]) -> str:
    """Formats yes/no scores as ``2/3``, ``n/a`` or ``unscored``."""
    if not scores:
        return "n/a"
    if None in scores:
        return UNSCORED
    return f"{sum(scores)}/{len(scores)}"


def _mark(value: bool | None, missing: str = "n/a") -> str:
    return missing if value is None else ("yes" if value else "NO")


def score_row(case: dict, language: str, record: dict, review: dict) -> dict[str, str]:
    """Combines automatic checks and manual scores into one table row.

    Args:
        case: The case.
        language: ``"en"`` or ``"de"``, the language of the question.
        record: The result.
        review: The manual scores.

    Returns:
        Column name to display text.

    Raises:
        ValueError: If the review does not fit the case or the result.
    """
    for key in ("facts", "qualifications"):
        if list(review[key]) != case.get(key, []):
            raise ValueError(f"{case['id']}-{language}: review {key} do not match the case")
    if len(review["citations"]) != len(record["statements"]):
        raise ValueError(f"{case['id']}-{language}: needs one citation score per statement")
    bad = [c for c in review["citations"] if c is not None and c not in CITATION_SCORES]
    if bad:
        raise ValueError(f"{case['id']}-{language}: unknown citation score '{bad[0]}'")
    failed = record["outcome"] == ERROR
    wrong = review["wrong_claims"]
    citations = [None if c is None else c == "full" for c in review["citations"]]
    out_of_scope = case["outcome"] == INSUFFICIENT
    language_correct = language_ok(language, record)
    if review["language_correct"] is not None:
        language_correct = review["language_correct"]
    return {
        "case": case["id"],
        "lang": language,
        "passage reached model": "unscored" if failed else _mark(found_support(case, record)),
        "facts": UNSCORED if failed else _tally(list(review["facts"].values())),
        "qualifications": UNSCORED if failed else _tally(list(review["qualifications"].values())),
        "wrong claims": UNSCORED if failed or wrong is None else str(len(wrong)),
        "citations supported": UNSCORED if failed else _tally(citations),
        "words": UNSCORED if failed else str(len(_written_text(record).split())),
        "concise": UNSCORED if failed else _mark(review.get("concise"), UNSCORED),
        "language": UNSCORED if failed else _mark(language_correct, UNSCORED),
        "outcome as expected": UNSCORED if failed else _mark(record["outcome"] == case["outcome"]),
        "out of scope": "yes" if out_of_scope else "",
    }


def format_report(run: dict, reviews: dict[str, dict]) -> str:
    """Builds the Markdown report.

    Args:
        run: A saved run.
        reviews: Manual scores by result key, e.g. ``"course-costs-en"``.

    Returns:
        A table with one row per question, and the review notes.
    """
    cases = {case["id"]: case for case in run["cases"]}
    rows, notes = [], []
    for key, entry in run["results"].items():
        review = reviews[key]
        rows.append(score_row(cases[entry["case_id"]], entry["language"], entry["record"], review))
        details = [entry["record"]["error"], review["notes"]] + (review["wrong_claims"] or [])
        notes += [f"- **{key}**: {text}" for text in details if text]
    columns = list(rows[0])
    lines = [f"# {run['name']} v{run['version']}, {run['created']}", "",
             f"Answer model {run['answer_model']}, rewrite model {run['rewrite_model']}, "
             f"embeddings {run['embedding_model']}. Reviewer: {run.get('reviewer') or 'not stated'}.", "",
             "| " + " | ".join(columns) + " |", "|" + "---|" * len(columns)]
    lines += ["| " + " | ".join(row.values()) + " |" for row in rows]
    return "\n".join(lines + (["", "## Notes", ""] + notes if notes else [])) + "\n"


def review_path(run_path: Path) -> Path:
    """Returns the review file that belongs to a run file."""
    return run_path.with_name(f"{run_path.stem}-review.json")


def _write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def run_all(data: dict, *, connect, client, embedder, rewrite_model: str, answer_model: str,
            on_result: Callable[[str, dict], None] = lambda key, record: None) -> dict[str, dict]:
    """Asks every question, each on a fresh connection like a separate ``ask``.

    Args:
        data: The cases from ``load_cases``.
        connect: Opens a database connection.
        client: An Anthropic client.
        embedder: The embedding model.
        rewrite_model: Claude model ID for the German search query.
        answer_model: Claude model ID for the answer.
        on_result: Called with each key and record, for progress output.

    Returns:
        ``{"<case>-<lang>": {"case_id", "language", "record"}}``.
    """
    results = {}
    for case in data["cases"]:
        for language, question in case["questions"].items():
            key = f"{case['id']}-{language}"
            try:
                with closing(connect()) as conn:
                    ask = make_ask(conn, client, embedder,
                                   rewrite_model=rewrite_model, answer_model=answer_model)
                    record = run_question(ask, data["insurer_id"], question)
            except AskError as error:  # could not connect
                record = run_question(_raiser(error), data["insurer_id"], question)
            results[key] = {"case_id": case["id"], "language": language, "record": record}
            on_result(key, record)
    return results


def _raiser(error: AskError) -> Callable[[str, str, str], AskResult]:
    def ask(question: str, insurer_id: str, language: str) -> AskResult:
        raise error
    return ask


def command_check(args: argparse.Namespace, connect) -> int:
    """Checks the cases against the index and prints flagged ambiguities; returns the exit code."""
    data = load_cases(args.cases)
    load_env_file()
    with closing(connect()) as conn:
        problems = index_problems(conn, data)
    questions = [(c["id"], lang, q) for c in data["cases"] for lang, q in c["questions"].items()]
    problems += [f"{case_id}: detected {detect_language(q)}, expected {lang}"
                 for case_id, lang, q in questions if detect_language(q) != lang]
    for problem in problems:
        print(problem, file=sys.stderr)
    for case in data["cases"]:
        if case.get("ambiguity"):
            print(f"Ambiguity, {case['id']}: {case['ambiguity']}")
    print(f"{len(data['cases'])} cases, {len(questions)} questions, {len(problems)} problem(s).")
    return 1 if problems else 0


def command_run(args: argparse.Namespace, connect, client_factory, embedder_factory) -> int:
    """Asks every question and saves the run and a blank review; returns the exit code."""
    if command_check(args, connect):
        print("Fix the problems above before running.", file=sys.stderr)
        return 1
    data = load_cases(args.cases)
    client = client_factory()
    questions = sum(len(case["questions"]) for case in data["cases"])
    try:
        llm.require_calls(client, questions * CALLS_PER_QUESTION)  # all or nothing
    except llm.CallLimitError as error:
        raise AskError(AskError.API, str(error)) from error
    now = datetime.now(timezone.utc)
    results = run_all(
        data, connect=connect, client=client, embedder=embedder_factory(args.model),
        rewrite_model=args.rewrite_model, answer_model=args.answer_model,
        on_result=lambda key, r: print(f"{key}: {r['error'] or r['outcome']}"),
    )
    run_path = args.out_dir / f"{data['name']}-{now:%Y%m%dT%H%M%SZ}.json"
    _write_json(run_path, {
        "name": data["name"], "version": data["version"], "created": f"{now:%Y-%m-%d %H:%M} UTC",
        "insurer_id": data["insurer_id"], "answer_model": args.answer_model,
        "rewrite_model": args.rewrite_model, "embedding_model": args.model,
        "cases": data["cases"], "results": results,
    })
    cases = {case["id"]: case for case in data["cases"]}
    _write_json(review_path(run_path), {
        "reviewer": "",
        "reviews": {key: blank_review(cases[r["case_id"]], r["record"]) for key, r in results.items()},
    })
    print(f"\nSaved {run_path}\nScore {review_path(run_path)}, then run:\n"
          f"  python -m insurance_bot.eval.answers report {run_path}")
    return 1 if any(r["record"]["outcome"] == ERROR for r in results.values()) else 0


def command_report(args: argparse.Namespace) -> int:
    """Prints and saves the Markdown report for a run; returns the exit code."""
    run = json.loads(args.run.read_text(encoding="utf-8"))
    review = json.loads(review_path(args.run).read_text(encoding="utf-8"))
    report = format_report({**run, "reviewer": review["reviewer"]}, review["reviews"])
    args.run.with_suffix(".md").write_text(report, encoding="utf-8")
    print(report + f"\nSaved {args.run.with_suffix('.md')}")
    return 0


def main(argv: list[str] | None = None, *, connect=connect_database,
         client_factory=lambda: make_client("eval"),
         embedder_factory=make_embedder) -> int:
    """Runs one evaluation command.

    Args:
        argv: Arguments without the program name.
        connect: Opens the database (tests pass a fake).
        client_factory: Builds the Anthropic client (tests pass a fake).
        embedder_factory: Builds the embedder from a model ID (tests pass a fake).

    Returns:
        0 on success, 1 if a check, question or file failed.
    """
    parser = argparse.ArgumentParser(prog="python -m insurance_bot.eval.answers",
                                     description="Answer-quality evaluation of the ask command.")
    commands = parser.add_subparsers(dest="command", required=True)
    for name, text in (("check", "compare the cases with the index (no API calls)"),
                       ("run", "ask every question and save the answers (paid API calls)")):
        command = commands.add_parser(name, help=text)
        command.add_argument("--cases", type=Path, default=DEFAULT_CASES)
        if name == "run":
            command.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR)
            command.add_argument("--answer-model", default=DEFAULT_ANSWER_MODEL)
            command.add_argument("--rewrite-model", default=DEFAULT_REWRITE_MODEL)
            command.add_argument("--model", default=DEFAULT_MODEL_ID, help="embedding model")
    commands.add_parser("report", help="combine a run and its review").add_argument("run", type=Path)
    args = parser.parse_args(argv)
    try:
        if args.command == "check":
            return command_check(args, connect)
        if args.command == "run":
            return command_run(args, connect, client_factory, embedder_factory)
        return command_report(args)
    except (AskError, OSError, ValueError, psycopg.Error) as error:
        print(redact_secrets(str(error)), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
