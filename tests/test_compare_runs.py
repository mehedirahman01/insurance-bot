"""Tests for comparing saved benchmark runs (synthetic files, no TK text)."""

import json

import pytest

from insurance_bot.eval.compare_runs import load_run, load_runs, rank_rows, total_rows


def write_run(path, results, summary=None):
    summary = summary or {}
    path.write_text(json.dumps({"benchmark": "b", "top_k": 5, "summary": summary, "results": results}),
                    encoding="utf-8")
    return path


def result(case_id, method, rank, top="Top"):
    return {"case_id": case_id, "method": method, "query": f"{case_id}?", "rank": rank,
            "top_heading": top}


def test_ranks_misses_and_totals(tmp_path):
    newer = write_run(tmp_path / "b-20261210T021004Z.json", [
        result("a", "en_vector", None, top="Wrong heading"), result("a", "de_vector", 1),
        result("b", "en_vector", 3), result("b", "de_vector", 1),
    ], summary={"en_vector": {"cases": 2, "top1": 0, "topk": 1},
                "de_vector": {"cases": 2, "top1": 2, "topk": 2}})
    older = write_run(tmp_path / "b-20261210T015748Z.json", [result("a", "en_vector", 2)],
                      summary={"en_vector": {"cases": 1, "top1": 1, "topk": 1}})

    runs = load_runs([newer, older])

    assert [r["run"] for r in runs] == ["b-20261210T015748Z", "b-20261210T021004Z"]
    rows = rank_rows(runs)
    assert rows[1]["outcome"] == "MISS" and rows[1]["top_heading"] == "Wrong heading"
    assert rows[3]["outcome"] == "rank 3"
    totals = total_rows(runs)
    assert totals[0] == {"run": "b-20261210T015748Z", "method": "en_vector", "cases": 1,
                         "top1": 0, "topk": 1, "top_k": 5, "summary_matches": False}
    assert totals[2]["method"] == "de_vector" and totals[2]["top1"] == 2
    assert all(t["summary_matches"] for t in totals[1:])


def test_rejects_other_json(tmp_path):
    path = tmp_path / "x.json"
    path.write_text(json.dumps({"benchmark": "b", "top_k": 5, "summary": {}, "results": [{"rank": 1}]}))
    with pytest.raises(ValueError, match=r"results\[1\]\.case_id"):
        load_run(path)
