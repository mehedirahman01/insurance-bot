"""Offline tests for the bilingual retrieval benchmark."""

import json
from pathlib import Path

import pytest

from insurance_bot.eval import rewrite as rewrite_module
from insurance_bot.eval.retrieval import (
    METHODS,
    REWRITE_METHOD,
    format_report,
    load_benchmark,
    rank_of_expected,
    run_benchmark,
    score_case,
    summarize,
)
from insurance_bot.eval.rewrite import clean_rewrite, make_claude_rewriter

BENCHMARK = Path(__file__).resolve().parents[1] / "benchmarks" / "tk_bilingual_retrieval.json"
EXPECTED = {"heading": "Wer sind nahe Angehörige?", "final_url": "https://www.tk.de/pflegezeit"}


def row(heading, url="https://www.tk.de/pflegezeit"):
    return {"heading": heading, "final_url": url}


def test_repo_benchmark_is_valid_and_bilingual():
    benchmark = load_benchmark(BENCHMARK)

    assert benchmark["insurer_id"] == "tk" and benchmark["top_k"] == 5
    assert len(benchmark["cases"]) == 5
    assert benchmark["cases"][0]["question_en"] == "Who counts as a close relative for care leave?"
    assert benchmark["cases"][0]["expected"]["heading"] == "Wer sind nahe Angehörige?"
    assert len({c["expected"]["final_url"] for c in benchmark["cases"]}) == 5  # one per page


def test_repo_benchmark_stores_no_passage_text():
    for case in json.loads(BENCHMARK.read_text(encoding="utf-8"))["cases"]:
        assert set(case) <= {"id", "question_en", "question_de", "expected", "note"}
        assert set(case["expected"]) <= {"heading", "final_url", "chunk_id"}


def test_invalid_benchmarks_are_rejected(tmp_path):
    case = {"id": "a", "question_en": "q", "question_de": "f", "expected": {"heading": "h", "final_url": "u"}}
    path = tmp_path / "b.json"

    path.write_text(json.dumps({"name": "b", "status": "draft", "insurer_id": "tk", "cases": [case, case]}))
    with pytest.raises(ValueError, match="used twice"):
        load_benchmark(path)

    broken = {**case, "expected": {"heading": "h"}}
    path.write_text(json.dumps({"name": "b", "status": "draft", "insurer_id": "tk", "cases": [broken]}))
    with pytest.raises(ValueError, match="expected.final_url"):
        load_benchmark(path)


def test_rank_needs_matching_heading_and_url():
    results = [row("Pflegezeit"), row("Wer sind nahe Angehörige?", "https://www.tk.de/anders"),
               row("Wer sind nahe Angehörige?")]
    assert rank_of_expected(results, EXPECTED) == 3
    assert rank_of_expected(results[:2], EXPECTED) is None
    assert rank_of_expected([], EXPECTED) is None


def test_scores_summary_and_report_show_misses_with_top_result():
    case = {"id": "close-relatives", "expected": EXPECTED}
    results = [
        score_case(case, "en_vector", "Who counts…", [row("Rentenversicherung"), row("Pflegezeit")]),
        score_case(case, "de_keyword", "Wer zählt…", [row("Wer sind nahe Angehörige?")]),
        score_case(case, "de_vector", "Wer zählt…", [row("Pflegezeit"), row("Wer sind nahe Angehörige?")]),
    ]

    assert [r.rank for r in results] == [None, 1, 2]
    assert summarize(results) == {
        "en_vector": {"cases": 1, "top1": 0, "topk": 0},
        "de_keyword": {"cases": 1, "top1": 1, "topk": 1},
        "de_vector": {"cases": 1, "top1": 0, "topk": 1},
    }
    report = format_report(
        {"name": "b", "version": 1, "status": "reviewed", "insurer_id": "tk", "cases": [case]}, results, 5
    )
    assert "en_vector   MISS     top result: Rentenversicherung" in report
    assert "de_keyword  rank 1" in report
    assert "de_vector   top-1 0/1   top-5 1/1" in report


def test_methods_are_the_three_agreed_ones_plus_rewrite():
    assert METHODS == (
        ("en_vector", "question_en", "vector"),
        ("de_keyword", "question_de", "keyword"),
        ("de_vector", "question_de", "vector"),
    )
    assert REWRITE_METHOD == ("en_rewrite_de_vector", "question_en", "vector")


def test_stub_rewriter_gets_only_english_and_its_german_goes_to_vector_search(monkeypatch):
    benchmark = load_benchmark(BENCHMARK)
    searches = []

    def fake_search_rows(conn, query, insurer_id, limit, mode, embedder):
        searches.append((query, insurer_id, limit, mode, embedder))
        return [row("Wer sind nahe Angehörige?")], {}

    monkeypatch.setattr("insurance_bot.index.__main__.search_rows", fake_search_rows)
    received = []

    def stub_rewriter(*args, **kwargs):
        received.append((args, kwargs))
        return f"STUB-DE {len(received)}"

    embedder = object()
    results = run_benchmark(None, benchmark, embedder, 5, stub_rewriter)

    # Called once per case with exactly the English question and nothing else.
    assert received == [((case["question_en"],), {}) for case in benchmark["cases"]]
    # Each German output is searched exactly like de_vector: vector mode, same insurer, top 5.
    for number in range(1, 6):
        assert searches.count((f"STUB-DE {number}", "tk", 5, "vector", embedder)) == 1
    de_vector = [s for s in searches if s[0] in {c["question_de"] for c in benchmark["cases"]}
                 and s[3] == "vector"]
    assert {s[1:] for s in de_vector} == {("tk", 5, "vector", embedder)}
    rewritten = [r for r in results if r.method == "en_rewrite_de_vector"]
    assert [r.query for r in rewritten] == [f"STUB-DE {n}" for n in range(1, 6)]
    assert [r.method for r in results[:4]] == ["en_vector", "de_keyword", "de_vector",
                                               "en_rewrite_de_vector"]


def test_without_rewriter_only_the_three_methods_run(monkeypatch):
    monkeypatch.setattr("insurance_bot.index.__main__.search_rows", lambda *a: ([], {}))
    results = run_benchmark(None, load_benchmark(BENCHMARK), object(), 5)
    assert {r.method for r in results} == {"en_vector", "de_keyword", "de_vector"}


class FakeClaude:
    """Stands in for anthropic.Anthropic and records each request."""

    def __init__(self, text):
        self.requests = []
        self.messages = self
        self.text = text

    def create(self, **request):
        self.requests.append(request)
        block = type("Block", (), {"type": "text", "text": self.text})()
        return type("Response", (), {"stop_reason": "end_turn", "content": [block]})()


def test_claude_request_holds_only_the_english_question():
    benchmark = load_benchmark(BENCHMARK)
    case = benchmark["cases"][0]
    client = FakeClaude('„Wer gilt als naher Angehöriger bei der Pflegezeit?"\n')

    query = make_claude_rewriter("claude-haiku-5-5", client=client)(case["question_en"])

    assert query == "Wer gilt als naher Angehöriger bei der Pflegezeit?"
    request = client.requests[0]
    assert request["model"] == "claude-haiku-5-5"
    assert request["messages"] == [{"role": "user", "content": case["question_en"]}]
    sent = json.dumps(request, ensure_ascii=False)
    for secret in (case["question_de"], case["expected"]["heading"], case["expected"]["chunk_id"],
                   case["expected"]["final_url"]):
        assert secret not in sent


def test_clean_rewrite_keeps_first_line_and_rejects_empty():
    assert clean_rewrite("  Pflegezeit nahe Angehörige\n\nExtra") == "Pflegezeit nahe Angehörige"
    with pytest.raises(ValueError):
        clean_rewrite(" \n ")


def test_missing_sdk_gives_install_hint(monkeypatch):
    import builtins

    real_import = builtins.__import__

    def no_anthropic(name, *args, **kwargs):
        if name == "anthropic":
            raise ImportError(name)
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", no_anthropic)
    with pytest.raises(RuntimeError, match=r'pip install -e "\.\[llm\]"'):
        rewrite_module.make_claude_rewriter()
