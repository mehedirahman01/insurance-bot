"""Offline tests for the chat page's HTTP side and source search: fakes, no sockets."""

import io
import json
from datetime import date
from urllib.parse import urlsplit

import pytest

from insurance_bot.ask.answer import CitedStatement, number_passages
from insurance_bot.ask.conversation import ChatResult
from insurance_bot.ask.errors import AskError
from insurance_bot.ask.local_search import official_terms, search_sources
from insurance_bot.ask.pipeline import AskResult
from insurance_bot.web.app import FILES, STATIC, make_app
from insurance_bot.web.chat import Backend, saved_examples

HOST = "localhost:8000"
EN = "Who counts as a close relative for care leave?"
DE = "Wer zählt bei der Pflegezeit als naher Angehöriger?"
URL = "https://www.tk.de/pflegezeit"


def make_row(number, url=URL, text="Eltern und Kinder."):
    return {"chunk_id": f"tk-{number}", "insurer_id": "tk", "title": "Pflegezeit",
            "heading": f"Abschnitt {number}", "heading_path": ["Pflegezeit"], "source_url": url,
            "final_url": url, "text": text, "excerpt": text, "rank": 0.5}


def call(app, path="/api/chat", data=None, method=None, **headers):
    body = data if isinstance(data, bytes) else json.dumps(data).encode()
    environ = {"REQUEST_METHOD": method or ("GET" if data is None else "POST"), "PATH_INFO": path,
               "HTTP_HOST": HOST, "CONTENT_TYPE": "application/json",
               "CONTENT_LENGTH": str(len(body)), "wsgi.input": io.BytesIO(body), **headers}
    seen = {}
    result = b"".join(app(environ, lambda line, h: seen.update(code=int(line[:3]), headers=dict(h))))
    is_json = seen["headers"]["Content-Type"] == "application/json"
    return seen["code"], json.loads(result) if is_json else result.decode(), seen["headers"]


def app_with(search=lambda question, language: [make_row(1)], answer=None, **options):
    return make_app(Backend(search, answer, **options), frozenset({HOST}))


def result_with(*statements, follow_up="", unresolved=""):
    """Builds a pipeline result from (text, row numbers) pairs."""
    passages = number_passages([make_row(1), make_row(2), make_row(3, f"{URL}/b")])
    cited = [CitedStatement(text, tuple(passages[n - 1] for n in numbers)) for text, *numbers in statements]
    return AskResult("", passages, cited, unresolved, "answered", follow_up)


# Source search

def search(question):
    return {"message": question, "mode": "search"}


def test_search_lists_each_page_once():
    rows = [make_row(1), make_row(2), make_row(3, f"{URL}/b")]
    code, data, _ = call(app_with(lambda q, lang: rows), data=search(EN))
    assert code == 200 and data["type"] == "sources" and data["language"] == "en"
    assert [r["url"] for r in data["results"]] == [URL, f"{URL}/b"]
    assert "not an answer" in data["text"]


def test_german_questions_get_german_labels_and_umlauts_survive():
    code, data, _ = call(app_with(lambda q, lang: [make_row(1, text="Für Angehörige")]), data=search(DE))
    assert "keine Antwort" in data["text"] and data["results"][0]["excerpt"] == "Für Angehörige"


def test_links_outside_the_insurer_are_left_out():
    rows = [make_row(1, "https://www.tk.de.evil.example/x"), make_row(2, "javascript:alert(1)"),
            make_row(3, "http://www.tk.de/x")]
    _, data, _ = call(app_with(lambda q, lang: rows), data=search(EN))
    assert data["results"] == []


def test_unclear_language_is_never_asked_for():
    seen = []
    app = app_with(lambda q, lang: seen.append(lang) or [make_row(1)])
    for browser in ("de-AT", "fr-FR"):
        data = call(app, data={**search("Pflegekurs Kosten"), "browser_language": browser})[1]
        assert data["type"] == "sources" and data["last_language"] == ""
    assert seen == ["de", "en"]


def test_english_is_searched_by_meaning_plus_official_german_terms():
    used = []

    def searcher(name):
        return lambda query, insurer_id, limit: used.append((name, query)) or [make_row(len(used))]

    options = {"by_meaning": searcher("meaning"), "hybrid": searcher("hybrid")}
    assert len(search_sources("Does TK pay for braces?", "tk", "en", **options)) == 1  # same text once
    assert used == [("meaning", "Does pay for braces?"),
                    ("hybrid", "Kieferorthopädische Behandlung Does pay for braces?")]

    used.clear()
    search_sources(DE, "tk", "de", **options)
    assert used == [("hybrid", DE)]


@pytest.mark.parametrize(("question", "expected"), [
    ("How much is the co-payment?", "Zuzahlung"), ("Does TK pay for laser eye surgery?", ""),
    ("My child is sick", "Kinderkrankengeld"),
])
def test_official_terms(question, expected):
    assert official_terms(question) == expected


# Live answers are off unless enabled

def test_answers_are_refused_when_live_is_off():
    app = app_with()
    code, data, _ = call(app, data={"message": EN})
    assert code == 403 and "switched off" in data["error"] and data["can_search"] is True
    assert call(app, "/api/status")[1] == {"live": False, "answers_left": 0, "insurer": "TK"}


def test_status_shows_no_model():
    app = app_with(answer=lambda *_: ChatResult(EN, result=result_with(("Ok.", 1))),
                   calls_left=lambda: 5)
    assert call(app, "/api/status")[1] == {"live": True, "answers_left": 2, "insurer": "TK"}
    assert "model" not in (STATIC / "app.js").read_text()


def test_each_cited_page_is_listed_once():
    result = result_with(("Eltern.", 1, 2), ("Kinder.", 2), ("Auch Enkel.", 3, 1))
    _, data, _ = call(app_with(answer=lambda *_: ChatResult(DE, result=result)), data={"message": DE})
    assert [s["url"] for s in data["sources"]] == [URL, f"{URL}/b"]
    # Neighbouring sentences from the same page are marked once, like in the terminal.
    assert [i["sources"] for i in data["blocks"][0]["items"]] == [[], [1], [1, 2]]
    assert data["sources_label"] == "Quellen" and data["language"] == "de"


# HTTP checks

@pytest.mark.parametrize(("change", "code"), [
    ({"HTTP_HOST": "evil.example"}, 403),
    ({"HTTP_ORIGIN": "https://evil.example"}, 403),
    ({"HTTP_ORIGIN": f"http://{HOST}"}, 200),
    ({"CONTENT_TYPE": "text/plain"}, 415),
    ({"CONTENT_LENGTH": "999999"}, 413),
    ({"CONTENT_LENGTH": "-1"}, 400),
    ({"REQUEST_METHOD": "GET"}, 405),
])
def test_foreign_and_malformed_requests_are_refused(change, code):
    assert call(app_with(), data=search(EN), **change)[0] == code


def test_the_hosted_page_accepts_its_https_address_only():
    app = make_app(Backend(lambda q, lang: [make_row(1)]), frozenset({"bot.example.org"}),
                   frozenset({"https://bot.example.org"}))
    message = {"data": search(EN), "HTTP_HOST": "bot.example.org"}
    assert call(app, **message, HTTP_ORIGIN="https://bot.example.org")[0] == 200
    assert call(app, **message, HTTP_ORIGIN="http://bot.example.org")[0] == 403
    assert call(app, data=search(EN))[0] == 403  # Host localhost:8000
    assert call(app, "/health", HTTP_HOST="anything")[:2] == (200, "ok")


TURN = {"question": EN, "answer": "Parents."}


@pytest.mark.parametrize("data", [
    {"message": "  "}, {"message": "x" * 501}, {}, [], b"not json",
    {"message": EN, "mode": "free"}, {"message": EN, "extra": 1}, {"message": EN, "model": "claude"},
    {"message": EN, "history": [TURN] * 4}, {"message": EN, "history": [{**TURN, "answer": "x" * 601}]},
    {"message": EN, "language": "fr"}, {"message": EN, "browser_language": "x" * 36},
])
def test_bad_messages_are_refused(data):
    assert call(app_with(lambda *_: pytest.fail("must not search")), data=data)[0] == 400


def test_errors_hide_secrets_and_details(monkeypatch, capsys):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "super-secret-key")

    def failing(error):
        def search(question, language):
            raise error
        return call(app_with(search), data=globals()["search"](EN))

    code, data, _ = failing(AskError(AskError.DATABASE, "failed with super-secret-key"))
    assert code == 503 and "can't be searched" in data["error"] and data["can_search"] is False
    assert "super-secret" not in capsys.readouterr().err
    code, data, _ = failing(ValueError(EN))
    assert code == 500 and EN not in json.dumps(data) and EN not in capsys.readouterr().err


def test_pages_have_security_headers_and_no_inline_code():
    for path, (name, kind) in FILES.items():
        code, body, headers = call(app_with(), path)
        assert code == 200 and headers["Content-Type"] == kind and (STATIC / name).is_file()
        assert "default-src 'none'" in headers["Content-Security-Policy"]
    html = (STATIC / "index.html").read_text()
    assert "<script>" not in html and "style=" not in html
    assert "innerHTML" not in (STATIC / "app.js").read_text()
    assert call(app_with(), "/../.env")[0] == 404


def test_saved_examples_are_dated_and_cite_official_pages():
    examples = call(app_with(), "/api/examples")[1]
    assert examples == saved_examples() and {e["answer"]["language"] for e in examples} == {"en", "de"}
    for example in examples:
        assert date.fromisoformat(example["created"]) and example["model"]
        urls = [s["url"] for s in example["answer"]["sources"]]
        assert urls and len(urls) == len(set(urls))
        assert all(urlsplit(url)[:2] == ("https", "www.tk.de") for url in urls)
