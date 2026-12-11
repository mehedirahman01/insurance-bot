"""The live chat end to end, with fake Claude and a fake index: no network, no paid call.

Covers greetings, follow-ups, topic changes, language choice, account questions,
insufficient evidence and the daily budget.
"""

import io
import json
from types import SimpleNamespace

import pytest

from insurance_bot.ask import __main__ as ask_main
from insurance_bot.ask.conversation import (
    ACCOUNT_INSTRUCTIONS,
    CHAT_ANSWER_INSTRUCTIONS,
    CHAT_QUERY_INSTRUCTIONS,
    MAX_EVIDENCE_CHARS,
    Turn,
    chat_input,
)
from insurance_bot.ask.evidence import limit_evidence
from insurance_bot.ask.language import browser_language, chat_language
from insurance_bot.ask.small_talk import find_small_talk
from insurance_bot.insurers import INSURERS
from insurance_bot.llm import LimitedClient, Limits, UsageLog
from insurance_bot.web import __main__ as web_main
from insurance_bot.web.app import make_app
from insurance_bot.web.chat import DEMO_MODEL

HOST = "localhost:8000"
CARD_URL = "https://www.tk.de/karte"
SUPPORT = INSURERS["tk"].support_urls


def make_row(number, url=CARD_URL, text="Fordern Sie die neue Karte in der TK-App an."):
    return {"chunk_id": f"tk-{url[-5:]}-{number}", "insurer_id": "tk", "title": "Gesundheitskarte",
            "heading": f"Abschnitt {number}", "heading_path": ["Gesundheitskarte"], "source_url": url,
            "final_url": url, "text": text, "excerpt": text, "rank": 0.5}


class FakeClaude:
    """Plays both Claude calls. ``plans`` maps a message to the first call's output."""

    def __init__(self, plans=None, status="answered"):
        self.messages, self.requests = self, []
        self.plans, self.status = plans or {}, status

    def create(self, **request):
        self.requests.append(request)
        content = request["messages"][0]["content"]
        if request["system"] == CHAT_QUERY_INSTRUCTIONS:
            message = json.loads(content)["message"]
            reply = {"follows_up": False, "question": message, "about_account": False,
                     "questions": ["Frage?"], "keywords": "Gesundheitskarte",
                     **self.plans.get(message, {})}
        elif self.status == "insufficient_evidence":
            reply = {"status": "insufficient_evidence", "statements": [], "follow_up": "",
                     "unresolved": "The pages don't say this."}
        else:
            first = json.loads(content)["passages"][0]["id"]
            reply = {"status": "answered", "unresolved": "", "follow_up": "",
                     "statements": [{"text": "Order it in the TK app.", "citation_ids": [first],
                                     "layout": "prose"}]}
        return SimpleNamespace(stop_reason="end_turn", usage=None,
                               content=[SimpleNamespace(type="text", text=json.dumps(reply))])

    def answers(self):
        """The answer requests: (question, system prompt)."""
        return [(json.loads(r["messages"][0]["content"])["question"], r["system"])
                for r in self.requests if r["system"] != CHAT_QUERY_INSTRUCTIONS]

    def chats(self):
        """What the first call saw of each conversation."""
        return [json.loads(r["messages"][0]["content"])["chat"]
                for r in self.requests if r["system"] == CHAT_QUERY_INSTRUCTIONS]


class FakeConnection:
    def close(self):
        pass


class FakeEmbedder:
    model_id, dimensions = "m", 1

    def embed_query(self, text):
        return [1.0]


@pytest.fixture
def index(monkeypatch):
    """A fake index; records which pages were read whole."""
    pages = []
    monkeypatch.setattr(ask_main, "search_rows", lambda *_: ([make_row(1)], "test"))
    monkeypatch.setattr(ask_main, "read_pages",
                        lambda conn, urls, insurer: pages.extend(urls) or [make_row(9, u, f"Kontakt {u}") for u in urls])
    return pages


def chat_app(tmp_path, claude, calls=50):
    client = LimitedClient(claude, UsageLog(tmp_path / "web.sqlite"), Limits(calls), "web")
    backend = web_main.make_backend(FakeConnection, FakeEmbedder(), client)
    return make_app(backend, frozenset({HOST})), client


def post(app, message, **fields):
    body = json.dumps({"message": message, **fields}).encode()
    environ = {"REQUEST_METHOD": "POST", "PATH_INFO": "/api/chat", "HTTP_HOST": HOST,
               "CONTENT_TYPE": "application/json", "CONTENT_LENGTH": str(len(body)),
               "wsgi.input": io.BytesIO(body)}
    seen = {}
    result = b"".join(app(environ, lambda line, headers: seen.update(code=int(line[:3]))))
    return seen["code"], json.loads(result)


# Small talk costs nothing

@pytest.mark.parametrize(("message", "language"), [
    ("Hi", "en"), ("Hallo!", "de"), ("Thanks a lot!", "en"), ("Vielen Dank", "de"),
    ("What can you help with?", "en"), ("Wobei können Sie mir helfen?", "de"), ("Bye!", "en"),
])
def test_small_talk_is_answered_without_a_paid_call(index, tmp_path, message, language):
    claude = FakeClaude()
    app, client = chat_app(tmp_path, claude)
    code, data = post(app, message, browser_language="de-DE" if language == "en" else "en-US")
    assert code == 200 and data["type"] == "talk" and data["language"] == language
    assert claude.requests == [] and client.calls_left() == 50


def test_help_says_what_the_bot_can_not_do():
    from insurance_bot.ask.small_talk import REPLIES
    assert "can't see member accounts" in REPLIES["en"]["help"]
    assert "keine Mitgliedskonten" in REPLIES["de"]["help"]


def test_a_greeting_with_a_question_is_answered(index, tmp_path):
    claude = FakeClaude()
    app, _ = chat_app(tmp_path, claude)
    code, data = post(app, "Hi, does TK pay for braces?")
    assert code == 200 and data["type"] == "answer" and len(claude.requests) == 2
    assert [r["model"] for r in claude.requests] == [DEMO_MODEL, DEMO_MODEL] == ["claude-haiku-5-5"] * 2


@pytest.mark.parametrize(("message", "kind"), [
    ("Hi there 👋", "greeting"), ("Hey TK bot!", "greeting"), ("danke, tschüss", "thanks"),
    ("What can you help me with, please?", "help"), ("Hi, what can you do?", "help"),
    ("Does TK pay for braces?", None), ("Hi, does TK pay for braces?", None), ("TK", None),
    ("Thanks. And for children?", None),
])
def test_small_talk_must_be_the_whole_message(message, kind):
    found = find_small_talk(message)
    assert (found.kind if found else None) == kind


def test_yes_after_a_question_is_a_reply_not_small_talk(index, tmp_path):
    claude = FakeClaude()
    app, _ = chat_app(tmp_path, claude)
    asked = {"question": "How much will I pay each month?", "answer": "Are you an employee?"}
    assert post(app, "Yes", history=[asked])[1]["type"] == "answer"
    assert post(app, "Yes")[1]["type"] == "talk"


# Follow-ups and topic changes

def test_a_follow_up_about_a_replacement_card_keeps_its_context(index, tmp_path):
    first, second = "I lost my health card. What should I do?", "What if I need it tomorrow?"
    complete = "What if I need my replacement health card for a doctor's visit tomorrow?"
    claude = FakeClaude({second: {"follows_up": True, "question": complete}})
    app, _ = chat_app(tmp_path, claude)

    _, one = post(app, first)
    assert one["new_topic"] is True and one["turn"] == {"question": first,
                                                        "answer": "Order it in the TK app."}
    code, two = post(app, second, history=[one["turn"]], last_language=one["last_language"])
    assert code == 200 and two["new_topic"] is False and two["turn"]["question"] == complete
    assert claude.chats() == [[], [{"member": first, "assistant": "Order it in the TK app."}]]
    # The answer sees the complete question, never the chat.
    assert [question for question, _ in claude.answers()] == [first, complete]
    assert all("chat" not in r["messages"][0]["content"] for r in claude.requests[1::2])


def test_a_new_topic_drops_the_old_context(index, tmp_path):
    claude = FakeClaude({"Does TK pay for braces?": {"follows_up": False,
                                                     "question": "Does TK pay for my card's braces?"}})
    app, _ = chat_app(tmp_path, claude)
    turn = {"question": "I lost my health card. What should I do?", "answer": "Order it in the app."}
    _, data = post(app, "Does TK pay for braces?", history=[turn])
    assert data["new_topic"] is True and claude.answers()[0][0] == "Does TK pay for braces?"


def test_the_first_message_never_counts_as_a_follow_up(index, tmp_path):
    claude = FakeClaude({"And for kids?": {"follows_up": True, "question": "Made up context?"}})
    app, _ = chat_app(tmp_path, claude)
    assert post(app, "And for kids?")[1]["new_topic"] is True
    assert claude.answers()[0][0] == "And for kids?"


def test_only_the_last_turns_are_sent():
    history = [Turn(question=f"Q{n}", answer=f"A{n}") for n in range(5)]
    sent = json.loads(chat_input("Next?", history, "en"))
    assert [turn["member"] for turn in sent["chat"]] == ["Q2", "Q3", "Q4"]
    assert sent["language"] == "English"


def test_evidence_is_bounded_but_whole_passages_are_kept():
    rows = [{"text": "x" * 9000}, {"text": "y" * 9000}, {"text": "z" * 5000}]
    assert [r["text"][0] for r in limit_evidence(rows, MAX_EVIDENCE_CHARS)] == ["x", "z"]
    assert limit_evidence([{"text": "x" * 20000}], 100) == [{"text": "x" * 20000}]


# Language

@pytest.mark.parametrize(("message", "last", "browser", "expected"), [
    ("Wie bekomme ich eine neue Karte?", "", "en-US", ("de", True)),       # detected
    ("How do I get a new card?", "de", "de-DE", ("en", True)),             # a clear switch
    ("Und morgen?", "en", "en", ("en", False)),                            # short: stays
    ("And for kids?", "de", "de", ("de", False)),
    ("Pflegekurs Kosten", None, "de-AT", ("de", False)),                   # unclear first turn
    ("Pflegekurs Kosten", None, "fr-FR", ("en", False)),
    ("Meine Karte?", None, "en-US", ("de", True)),                         # one German word
    ("Was ist der difference between GKV und PKV?", None, "en", ("de", True)),  # mixed
])
def test_chat_language(message, last, browser, expected):
    assert chat_language(message, last, browser) == expected


@pytest.mark.parametrize(("tag", "expected"), [("de-CH", "de"), ("EN_gb", "en"), ("", "en"), ("tr", "en")])
def test_browser_language(tag, expected):
    assert browser_language(tag) == expected


def test_language_follows_the_chat_and_can_be_overridden(index, tmp_path):
    app, _ = chat_app(tmp_path, FakeClaude(), calls=20)
    hi = post(app, "Hi", browser_language="de-DE")[1]
    assert (hi["language"], hi["last_language"]) == ("en", "")       # "Hi" is English, not certain
    de = post(app, "Wie bekomme ich eine neue Karte?")[1]
    assert (de["language"], de["last_language"]) == ("de", "de")
    short = post(app, "Und morgen?", last_language="de", browser_language="en-US")[1]
    assert (short["language"], short["sources_label"]) == ("de", "Quellen")
    assert post(app, "Hi", last_language="de")[1]["text"].startswith("Hallo")
    switched = post(app, "How do I get a new card?", last_language="de")[1]
    assert (switched["language"], switched["last_language"]) == ("en", "en")
    forced = post(app, "How do I get a new card?", language="de")[1]
    assert (forced["language"], forced["sources_label"]) == ("de", "Quellen")


# Account questions, missing evidence, budget

def test_account_questions_point_to_the_official_channel(index, tmp_path):
    claude = FakeClaude({"Where is my card?": {"about_account": True}})
    app, _ = chat_app(tmp_path, claude)
    code, data = post(app, "Where is my card?")
    assert code == 200 and "can't see your TK account" in data["note"]
    assert claude.answers() == [("Where is my card?", ACCOUNT_INSTRUCTIONS)]
    assert set(SUPPORT) <= set(index) and SUPPORT
    sent = json.loads(claude.requests[1]["messages"][0]["content"])["passages"]
    assert len(sent) == 1 + len(SUPPORT)  # the found page plus the contact pages


def test_general_questions_get_the_chat_instructions(index, tmp_path):
    claude = FakeClaude()
    app, _ = chat_app(tmp_path, claude)
    post(app, "How do I get a new card?")
    assert claude.answers()[0][1] == CHAT_ANSWER_INSTRUCTIONS and not set(SUPPORT) & set(index)
    assert [r["max_tokens"] for r in claude.requests] == [800, 2500]


def test_insufficient_evidence_is_said_plainly(index, tmp_path):
    app, _ = chat_app(tmp_path, FakeClaude(status="insufficient_evidence"))
    code, data = post(app, "Does TK pay for laser eye surgery?")
    assert code == 200 and "enough evidence" in data["message"] and data["sources"] == []
    assert data["unresolved"] == "The pages don't say this." and data["blocks"] == []


def test_an_exhausted_budget_offers_free_search(index, tmp_path):
    claude = FakeClaude()
    app, client = chat_app(tmp_path, claude, calls=3)
    code, data = post(app, "How do I get a new card?")
    assert code == 200 and data["answers_left"] == 0 and client.calls_left() == 1

    code, data = post(app, "Wie bekomme ich eine neue Karte?")
    assert code == 503 and data["can_search"] is True and "Tageslimit" in data["error"]
    assert len(claude.requests) == 2  # refused before the rewrite was paid for
    assert post(app, "Wie bekomme ich eine neue Karte?", mode="search")[0] == 200
    assert post(app, "Danke!")[1]["type"] == "talk"


def test_failed_calls_count_and_are_not_retried(index, tmp_path):
    class Failing(FakeClaude):
        def create(self, **request):
            self.requests.append(request)
            raise TimeoutError("How do I get a new card?")

    claude = Failing()
    app, client = chat_app(tmp_path, claude)
    code, data = post(app, "How do I get a new card?")
    assert code == 503 and data["can_search"] and "can't write an answer" in data["error"]
    assert len(claude.requests) == 1 and client.calls_left() == 49


def test_the_web_budget_is_separate(monkeypatch, tmp_path):
    anthropic = pytest.importorskip("anthropic")
    monkeypatch.setattr(anthropic, "Anthropic", lambda **options: None)
    monkeypatch.setenv("INSURANCE_BOT_WEB_USAGE_PATH", str(tmp_path / "web.sqlite"))
    monkeypatch.delenv("INSURANCE_BOT_WEB_DAILY_CALLS", raising=False)
    monkeypatch.setenv("INSURANCE_BOT_DAILY_CALLS", "50")
    client = web_main.make_web_client()
    assert client.calls_left() == 50
    monkeypatch.setenv("INSURANCE_BOT_WEB_DAILY_CALLS", "2")
    assert web_main.make_web_client().calls_left() == 2


# Starting the server

def run_main(monkeypatch, *argv, **options):
    """Runs main() without serving; returns the exit code and the backend."""
    made = []

    class Server:
        server_address = ("127.0.0.1", 8000)
        serve_forever = __enter__ = lambda self: None
        __exit__ = lambda self, *_: None

    monkeypatch.setattr(web_main, "load_env_file", lambda: None)
    monkeypatch.setattr(web_main, "quiet_model_loading", lambda: None)
    monkeypatch.setattr(web_main.db, "count_passages", options.pop("count", lambda *_: 7))
    monkeypatch.setattr(web_main, "make_server",
                        lambda backend, port, tunnel="": made.append((backend, tunnel)) or Server())
    code = web_main.main(list(argv), **{"connect": FakeConnection,
                                        "embedder_factory": lambda _: FakeEmbedder(), **options})
    return code, [backend for backend, _ in made]


def test_without_live_no_client_is_even_created(monkeypatch, capsys):
    code, [backend] = run_main(monkeypatch, client_factory=lambda: pytest.fail("no client"))
    assert code == 0 and backend.answer is None
    assert "Answers:   off" in capsys.readouterr().out


def test_live_uses_the_configured_model(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("INSURANCE_BOT_DEMO_MODEL", "claude-sonnet-5-5")
    claude = FakeClaude()
    client = LimitedClient(claude, UsageLog(tmp_path / "u.sqlite"), Limits(6), "web")
    monkeypatch.setattr(ask_main, "search_rows", lambda *_: ([make_row(1)], "test"))
    code, [backend] = run_main(monkeypatch, "--live", client_factory=lambda: client)
    assert code == 0 and "LIVE with claude-sonnet-5-5, 6 Claude calls left" in capsys.readouterr().out
    backend.answer("How do I get a new card?", [], "en")
    assert [r["model"] for r in claude.requests] == ["claude-haiku-5-5", "claude-sonnet-5-5"]


def test_startup_problems_explain_the_fix(monkeypatch, capsys):
    def no_database():
        from insurance_bot.ask.errors import AskError
        raise AskError(AskError.DATABASE, "Is it running? Try: docker compose up -d")

    assert run_main(monkeypatch, connect=no_database) == (1, [])
    assert run_main(monkeypatch, count=lambda *_: 0) == (1, [])
    err = capsys.readouterr().err
    assert "docker compose up -d" in err and "index is empty" in err


def test_model_loading_output_is_swallowed(capsys):
    class Noisy(FakeEmbedder):
        def embed_query(self, text):
            import sys
            print("Loading weights: 100%", file=sys.stderr)
            return [1.0]

    web_main.load_model(Noisy())
    assert capsys.readouterr().err == ""


def test_a_real_server_answers_on_this_computer_only():
    import threading
    import urllib.request

    from insurance_bot.web.chat import Backend

    server = web_main.make_server(Backend(lambda q, lang: [make_row(1)]), 0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        assert server.server_address[0] == "127.0.0.1"
        with urllib.request.urlopen(f"http://127.0.0.1:{server.server_port}/api/status", timeout=5) as response:
            assert json.load(response)["live"] is False
    finally:
        server.shutdown()
        server.server_close()


@pytest.mark.parametrize(("environ", "expected"), [
    ({"INSURANCE_BOT_PUBLIC_HOST": "Bot.Example.org"}, ("bot.example.org", True)),
    ({"INSURANCE_BOT_PUBLIC_HOST": "bot.example.org", "INSURANCE_BOT_LIVE": "0"}, ("bot.example.org", False)),
    ({"INSURANCE_BOT_PUBLIC_HOST": "localhost"}, ("localhost", True)),
    ({}, "Set INSURANCE_BOT_PUBLIC_HOST"),
    ({"INSURANCE_BOT_PUBLIC_HOST": "https://bot.example.org"}, "without https"),
    ({"INSURANCE_BOT_PUBLIC_HOST": "bot.example.org", "INSURANCE_BOT_LIVE": "yes"}, "0 or 1"),
])
def test_production_settings(environ, expected):
    from insurance_bot.web.production import read_settings

    if isinstance(expected, tuple):
        assert read_settings(environ) == expected
    else:
        with pytest.raises(RuntimeError, match=expected):
            read_settings(environ)


def test_a_tunnel_address_is_accepted_only_over_https():
    from insurance_bot.web.chat import Backend

    server = web_main.make_server(Backend(lambda q, lang: [make_row(1)]), 0, "abc.trycloudflare.com")
    try:
        body = json.dumps({"message": "Hi"}).encode()

        def status(host, origin):
            environ = {"REQUEST_METHOD": "POST", "PATH_INFO": "/api/chat", "HTTP_HOST": host,
                       "HTTP_ORIGIN": origin, "CONTENT_TYPE": "application/json",
                       "CONTENT_LENGTH": str(len(body)), "wsgi.input": io.BytesIO(body)}
            seen = {}
            b"".join(server.get_app()(environ, lambda line, h: seen.update(code=int(line[:3]))))
            return seen["code"]

        assert status("abc.trycloudflare.com", "https://abc.trycloudflare.com") == 200
        assert status("abc.trycloudflare.com", "http://abc.trycloudflare.com") == 403
        assert status("evil.trycloudflare.com", "https://evil.trycloudflare.com") == 403
    finally:
        server.server_close()


@pytest.mark.parametrize("url", ["http://abc.trycloudflare.com", "https://abc.trycloudflare.com/x",
                                 "https://a:b@abc.trycloudflare.com", "abc.trycloudflare.com"])
def test_a_bad_tunnel_address_is_refused(url):
    with pytest.raises(ValueError, match="--public-url"):
        web_main.public_host(url)
    assert web_main.public_host("https://ABC.trycloudflare.com/") == "abc.trycloudflare.com"
