"""Tests for hosting: the reviewer login, Cloud Run settings and the budget in PostgreSQL.

The PostgreSQL tests need TEST_DATABASE_URL and skip without it. No test calls Claude.
"""

import base64
import io
import threading
from types import SimpleNamespace

import pytest

from insurance_bot.llm import CallLimitError, LimitedClient, Limits, PostgresUsageLog
from insurance_bot.web import __main__ as web_main
from insurance_bot.web.app import make_app, require_login
from insurance_bot.web.production import read_login, read_port

PASSWORD = "correct-horse-battery"


def hello(environ, start_response):
    start_response("200 OK", [("Content-Type", "text/plain")])
    return [b"hello"]


def call(app, path="/", login=None, header=None):
    environ = {"REQUEST_METHOD": "GET", "PATH_INFO": path, "wsgi.input": io.BytesIO()}
    if login:
        environ["HTTP_AUTHORIZATION"] = "Basic " + base64.b64encode(login.encode()).decode()
    if header:
        environ["HTTP_AUTHORIZATION"] = header
    seen = {}
    body = b"".join(app(environ, lambda status, headers: seen.update(code=int(status[:3]),
                                                                     headers=dict(headers))))
    return seen["code"], seen["headers"], body


# The reviewer login, for hosts without Caddy

def test_the_login_is_asked_before_anything_else():
    app = require_login(hello, "reviewer", PASSWORD)
    code, headers, body = call(app, "/")
    assert code == 401 and headers["WWW-Authenticate"].startswith("Basic") and b"hello" not in body
    assert call(app, "/api/status")[0] == 401
    assert call(app, "/", f"reviewer:{PASSWORD}") == (200, {"Content-Type": "text/plain"}, b"hello")


@pytest.mark.parametrize("login,header", [
    ("reviewer:wrong-password!", None),
    (f"someone:{PASSWORD}", None),
    (f"reviewer:{PASSWORD}x", None),
    (None, f"Bearer {PASSWORD}"),
    (None, "Basic not-base64!!"),
    (None, "Basic "),
])
def test_a_wrong_login_is_refused(login, header):
    assert call(require_login(hello, "reviewer", PASSWORD), "/", login, header)[0] == 401


def test_health_stays_open_and_says_nothing():
    assert call(require_login(hello, "reviewer", PASSWORD), "/health")[0] == 200


@pytest.mark.parametrize("user,password", [("", PASSWORD), ("reviewer", "short")])
def test_a_weak_login_is_refused_at_start(user, password):
    with pytest.raises(ValueError):
        require_login(hello, user, password)


@pytest.mark.parametrize("environ,expected", [
    ({"REVIEWER_USER": "reviewer", "REVIEWER_PASSWORD": PASSWORD}, ("reviewer", PASSWORD)),
    ({"INSURANCE_BOT_LOGIN": "app", "REVIEWER_USER": "r", "REVIEWER_PASSWORD": PASSWORD},
     ("r", PASSWORD)),
    ({"INSURANCE_BOT_LOGIN": "proxy"}, None),
    ({"INSURANCE_BOT_LOGIN": "none"}, None),  # public, but only when said explicitly
    ({}, "REVIEWER_PASSWORD"),  # no setting at all: the demo must not start unprotected
    ({"REVIEWER_USER": "reviewer", "REVIEWER_PASSWORD": "short"}, "REVIEWER_PASSWORD"),
    ({"INSURANCE_BOT_LOGIN": "off"}, "app, proxy or none"),
])
def test_login_settings(environ, expected):
    if isinstance(expected, str):
        with pytest.raises(RuntimeError, match=expected):
            read_login(environ)
    else:
        assert read_login(environ) == expected


@pytest.mark.parametrize("environ,expected", [
    ({}, 8000), ({"PORT": "8080"}, 8080), ({"PORT": ""}, 8000), ({"PORT": "http"}, None),
    ({"PORT": "70000"}, None),
])
def test_the_port_comes_from_cloud_run(environ, expected):
    if expected is None:
        with pytest.raises(RuntimeError, match="PORT"):
            read_port(environ)
    else:
        assert read_port(environ) == expected


class SlowEmbedder:
    """Counts how often the model is loaded."""

    model_id, dimensions = "test", 2

    def __init__(self):
        self.calls = 0

    def embed_query(self, text):
        self.calls += 1
        return [1.0, 0.0]


def test_the_page_opens_before_the_model_is_loaded(monkeypatch):
    monkeypatch.setattr(web_main, "check_index", lambda connect: 1)
    embedder = SlowEmbedder()
    backend, _, _ = web_main.prepare(None, lambda model_id: embedder, None, live=False, preload=False)
    app = make_app(backend, frozenset({"demo.test"}))

    def get(path):
        seen = {}
        body = b"".join(app({"REQUEST_METHOD": "GET", "PATH_INFO": path, "HTTP_HOST": "demo.test"},
                            lambda status, headers: seen.update(code=int(status[:3]))))
        return seen["code"], body

    assert get("/")[0] == get("/api/status")[0] == 200 and embedder.calls == 0
    assert get("/api/ready") == (200, b'{"ready": true}') and embedder.calls == 1
    get("/api/ready")
    assert embedder.calls == 1  # loaded once


def test_the_model_loads_at_start_unless_told_otherwise(monkeypatch):
    monkeypatch.setattr(web_main, "check_index", lambda connect: 1)
    embedder = SlowEmbedder()
    web_main.prepare(None, lambda model_id: embedder, None, live=False)
    assert embedder.calls == 1


def test_the_image_uses_the_onnx_model(monkeypatch):
    from insurance_bot.index.__main__ import make_embedder
    from insurance_bot.index.embeddings import (
        DEFAULT_MODEL_ID, OnnxE5Embedder, SentenceTransformerEmbedder)

    monkeypatch.delenv("INSURANCE_BOT_E5_ONNX_DIR", raising=False)
    assert isinstance(make_embedder(DEFAULT_MODEL_ID), SentenceTransformerEmbedder)
    monkeypatch.setenv("INSURANCE_BOT_E5_ONNX_DIR", "/opt/e5")
    assert isinstance(make_embedder(DEFAULT_MODEL_ID), OnnxE5Embedder)
    assert isinstance(make_embedder("other/model"), SentenceTransformerEmbedder)


def test_the_web_budget_can_live_in_the_database(monkeypatch):
    anthropic = pytest.importorskip("anthropic")
    monkeypatch.setattr(anthropic, "Anthropic", lambda **options: None)
    client = web_main.make_web_client({"INSURANCE_BOT_WEB_USAGE_PATH": "postgres",
                                       "DATABASE_URL": "postgresql://u:p@localhost:1/x"})
    assert isinstance(client._log, PostgresUsageLog)


def test_a_database_problem_blocks_paid_calls():
    def broken():
        raise OSError("no route to host")

    log = PostgresUsageLog(broken)
    with pytest.raises(CallLimitError, match="no paid call"):
        log.start(Limits(50), "web", "answer", "claude-haiku-5-5")


# The budget in PostgreSQL (needs TEST_DATABASE_URL)

@pytest.fixture
def connect(conn):
    """Opens new connections to the test's throwaway schema, like separate containers."""
    import psycopg

    url = conn.info.dsn
    password = conn.info.password
    schema = conn.execute("SELECT current_schema()").fetchone()[0]
    return lambda: psycopg.connect(url, password=password, autocommit=True,
                                   options=f"-c search_path={schema}")


class FakeMessages:
    def __init__(self, fail=False):
        self.requests, self.fail = [], fail

    def create(self, **request):
        self.requests.append(request)
        if self.fail:
            raise TimeoutError("slow")
        return SimpleNamespace(stop_reason="end_turn",
                               usage=SimpleNamespace(input_tokens=900, output_tokens=40))


def test_the_database_budget_survives_a_restart(connect):
    fake = FakeMessages()
    client = LimitedClient(SimpleNamespace(messages=fake), PostgresUsageLog(connect), Limits(3), "web")
    for _ in range(2):
        client.create(model="claude-haiku-5-5", max_tokens=100)

    restarted = LimitedClient(SimpleNamespace(messages=fake), PostgresUsageLog(connect), Limits(3), "web")
    assert restarted.calls_left() == 1
    restarted.create(model="claude-haiku-5-5", max_tokens=100)
    with pytest.raises(CallLimitError, match="3 of 3"):
        restarted.create(model="claude-haiku-5-5", max_tokens=100)
    assert len(fake.requests) == 3

    with connect() as conn:
        rows = conn.execute("SELECT outcome, input_tokens, output_tokens FROM usage_calls").fetchall()
    assert rows == [("ok", 900, 40)] * 3  # tokens, never the question


def test_failed_calls_count_too(connect):
    client = LimitedClient(SimpleNamespace(messages=FakeMessages(fail=True)),
                           PostgresUsageLog(connect), Limits(2), "web")
    with pytest.raises(TimeoutError):
        client.create(model="claude-haiku-5-5", max_tokens=100)
    assert client.calls_left() == 1


def test_concurrent_requests_never_exceed_the_limit(connect):
    log = PostgresUsageLog(connect)
    log.calls_today()  # creates the tables
    booked, refused = [], []

    def book():
        try:
            booked.append(PostgresUsageLog(connect).start(Limits(5), "web", "answer", "m"))
        except CallLimitError:
            refused.append(1)

    threads = [threading.Thread(target=book) for _ in range(20)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert len(booked) == 5 and len(refused) == 15 and log.calls_today() == 5
