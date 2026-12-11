"""Offline tests for the answer-quality evaluation: fake database, embedder and Claude."""

import json
from pathlib import Path

import pytest

from insurance_bot.ask import __main__ as ask_main
from insurance_bot.ask.queries import QUERY_INSTRUCTIONS
from insurance_bot.eval import answers

EN = "Who counts as a close relative for care leave?"
DE = "Wer zählt bei der Pflegezeit als naher Angehöriger?"
SECRET_FACT = "EXPECTED-FACT-FOR-THE-REVIEWER"
CASE = {"id": "relatives", "questions": {"en": EN, "de": DE}, "outcome": "answered",
        "facts": [SECRET_FACT], "qualifications": ["EXPECTED-QUALIFICATION"],
        "support": [{"chunk_id": "tk-abc-001", "content_hash": "h1"}]}
OUT_OF_SCOPE = {"id": "dental", "questions": {"en": "Does TK pay for my dental implants?"},
                "outcome": "insufficient_evidence"}


def row(number):
    return {"chunk_id": f"tk-abc-{number:03d}", "insurer_id": "tk", "title": "T", "heading": "H",
            "heading_path": ["H"], "source_url": "u", "final_url": "u", "text": f"Eltern {number}.", "rank": 0.9}


class FakeConnection:
    def __init__(self, stored=(("tk-abc-001", "h1"),)):
        self.stored = stored

    def execute(self, *_):
        return self

    def fetchall(self):
        return list(self.stored)

    def close(self):
        pass


class FakeClaude:
    """Insufficient for implants, otherwise one cited statement; records every request."""

    def __init__(self):
        self.messages, self.requests = self, []

    def create(self, **request):
        self.requests.append(request)
        user = request["messages"][0]["content"]
        if request["system"] == QUERY_INSTRUCTIONS:
            reply = json.dumps({"questions": ["Nahe Angehörige?"], "keywords": "Pflegezeit"})
        elif "implants" in user:
            reply = json.dumps({"status": "insufficient_evidence", "statements": [], "follow_up": "",
                                "unresolved": "The pages do not say what is covered for implants."})
        else:
            text = ("Parents and children are covered by the rule." if '"English"' in user
                    else "Eltern und Kinder zählen nach der Seite dazu.")
            reply = json.dumps({"status": "answered", "unresolved": "", "follow_up": "",
                                "statements": [{"text": text, "citation_ids": ["S1"], "layout": "prose"}]})
        block = type("Block", (), {"type": "text", "text": reply})()
        return type("Response", (), {"stop_reason": "end_turn", "content": [block]})()


@pytest.fixture
def cases_file(tmp_path):
    path = tmp_path / "cases.json"
    path.write_text(json.dumps({"name": "t", "version": 1, "insurer_id": "tk",
                                "cases": [CASE, OUT_OF_SCOPE]}), encoding="utf-8")
    return path


@pytest.fixture
def run_eval(monkeypatch, cases_file, tmp_path):
    """Runs the real command through the real ask pipeline with fakes at the edges."""

    def run(*argv, claude=None, connect=FakeConnection, rows=(row(1), row(2))):
        monkeypatch.setattr(ask_main, "search_rows", lambda *a, **k: (list(rows), "fake"))
        monkeypatch.setattr(ask_main, "read_pages", lambda *a: [])
        monkeypatch.setattr(answers, "load_env_file", lambda: None)
        argv = list(argv) + ["--cases", str(cases_file)]
        if argv[0] == "run":
            argv += ["--out-dir", str(tmp_path / "out")]
        return answers.main(argv, connect=connect, client_factory=lambda: claude or FakeClaude(),
                            embedder_factory=lambda _: None)

    return run


def saved(tmp_path):
    [path] = [p for p in (tmp_path / "out").glob("*.json") if not p.stem.endswith("-review")]
    return path, json.loads(path.read_text()), json.loads(answers.review_path(path).read_text())


def test_expectations_never_reach_a_model(run_eval):
    claude = FakeClaude()
    assert run_eval("run", claude=claude) == 0

    sent = json.dumps(claude.requests, ensure_ascii=False)
    assert SECRET_FACT not in sent and "EXPECTED-QUALIFICATION" not in sent
    assert "tk-abc-001" not in sent
    answer_request = next(r for r in claude.requests if r["system"] != QUERY_INSTRUCTIONS)
    assert set(json.loads(answer_request["messages"][0]["content"])) == {
        "question", "answer_language", "today", "passages"}


def test_run_saves_answers_and_an_unscored_review(run_eval, tmp_path):
    assert run_eval("run") == 0
    _, run, review = saved(tmp_path)

    assert list(run["results"]) == ["relatives-en", "relatives-de", "dental-en"]
    record = run["results"]["relatives-en"]["record"]
    assert record["detected_language"] == "en" and record["outcome"] == "answered"
    assert [p["chunk_id"] for p in record["passages"]] == ["tk-abc-001", "tk-abc-002"]
    assert run["results"]["dental-en"]["record"]["outcome"] == "insufficient_evidence"
    assert review["reviews"]["relatives-de"] == {
        "facts": {SECRET_FACT: None}, "qualifications": {"EXPECTED-QUALIFICATION": None},
        "wrong_claims": None, "citations": [None], "concise": None,
        "language_correct": None, "notes": ""}


def test_report_keeps_unscored_cells_and_shows_scores(run_eval, tmp_path, capsys):
    run_eval("run")
    path, _, review = saved(tmp_path)
    scored = review["reviews"]["relatives-en"]
    scored.update(facts={SECRET_FACT: True}, qualifications={"EXPECTED-QUALIFICATION": False},
                  wrong_claims=["Says cousins count."], citations=["partial"])
    answers.review_path(path).write_text(json.dumps(review))
    capsys.readouterr()

    assert answers.main(["report", str(path)]) == 0
    out = capsys.readouterr().out
    assert "| relatives | en | yes | 1/1 | 0/1 | 1 | 0/1 | 8 | unscored | yes | yes |  |" in out
    assert "| relatives | de | yes | unscored | unscored | unscored | unscored | 8 | unscored | yes | yes |  |" in out
    assert "| dental | en | n/a | n/a | n/a | unscored | n/a | 10 | unscored | yes | yes | yes |" in out
    assert "Says cousins count." in out
    assert path.with_suffix(".md").read_text() in out


def test_missing_support_and_wrong_outcome_show_as_no():
    record = {"outcome": "insufficient_evidence", "passages": [row(2)], "statements": [], "unresolved": "x"}
    table_row = answers.score_row(CASE, "en", record, answers.blank_review(CASE, record))
    assert table_row["passage reached model"] == "NO" and table_row["outcome as expected"] == "NO"


def test_any_passage_from_a_group_of_alternatives_is_enough():
    case = {**CASE, "support": [[{"chunk_id": "tk-abc-001"}, {"chunk_id": "tk-abc-002"}]]}
    record = {"outcome": "answered", "passages": [row(2)], "statements": [], "unresolved": ""}
    assert answers.found_support(case, record) is True
    assert answers.found_support(case, {**record, "passages": [row(3)]}) is False


def test_wrong_answer_language_is_flagged():
    record = {"outcome": "answered", "passages": [], "unresolved": "",
              "statements": [{"text": "Die Eltern und die Kinder zählen dazu.", "citations": ["S1"]}]}
    assert answers.language_ok("en", record) is False


def test_failed_questions_are_recorded_and_stay_unscored(run_eval, tmp_path):
    class Broken(FakeClaude):
        def create(self, **request):
            raise RuntimeError("boom sk-ant-secret")

    assert run_eval("run", claude=Broken()) == 1
    _, run, review = saved(tmp_path)
    record = run["results"]["relatives-de"]["record"]
    assert record["outcome"] == "error" and "sk-ant-secret" not in record["error"]
    table_row = answers.score_row(CASE, "de", record, review["reviews"]["relatives-de"])
    assert {v for k, v in table_row.items() if k not in ("case", "lang", "out of scope")} == {"unscored"}


@pytest.mark.parametrize(("stored", "expected"), [
    ((), "not in the index"), ((("tk-abc-001", "new"),), "changed, recheck"),
])
def test_run_stops_before_paid_calls_if_the_index_changed(run_eval, capsys, stored, expected):
    claude = FakeClaude()
    assert run_eval("run", claude=claude, connect=lambda: FakeConnection(stored)) == 1
    assert claude.requests == [] and expected in capsys.readouterr().err


def test_review_must_fit_the_result():
    record = {"outcome": "answered", "passages": [], "unresolved": "",
              "statements": [{"text": "x", "citations": ["S1"]}]}
    review = answers.blank_review(CASE, record)
    with pytest.raises(ValueError, match="one citation score per statement"):
        answers.score_row(CASE, "en", record, {**review, "citations": []})
    with pytest.raises(ValueError, match="unknown citation score"):
        answers.score_row(CASE, "en", record, {**review, "citations": ["good"]})


def test_committed_cases_load_and_are_detected_in_their_language():
    data = answers.load_cases(Path(__file__).parent.parent / "benchmarks/tk_answer_quality.json")
    questions = [(lang, q) for c in data["cases"] for lang, q in c["questions"].items()]
    assert len(data["cases"]) == 20 and len(questions) == 26
    assert all(answers.detect_language(q) == lang for lang, q in questions)
