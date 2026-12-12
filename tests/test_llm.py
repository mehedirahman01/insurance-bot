"""Offline tests for the spending limits: no network, fake Claude client."""

import sqlite3
from datetime import date
from types import SimpleNamespace

import pytest

from insurance_bot import llm
from insurance_bot.llm import CallLimitError, LimitedClient, Limits, UsageLog, read_limits

REQUEST = {"model": "claude-haiku-5-5", "max_tokens": 16000,
           "messages": [{"role": "user", "content": "My secret question"}]}


class FakeClient:
    def __init__(self, error=None):
        self.messages, self.error, self.requests = self, error, []

    def create(self, **request):
        self.requests.append(request)
        if self.error:
            raise self.error
        usage = SimpleNamespace(input_tokens=100, cache_read_input_tokens=20,
                                cache_creation_input_tokens=None, output_tokens=30)
        return SimpleNamespace(stop_reason="end_turn", usage=usage)


@pytest.fixture
def path(tmp_path):
    return tmp_path / "data" / "usage.sqlite"


def rows(path):
    conn = sqlite3.connect(path)
    try:
        return conn.execute("SELECT command, purpose, model, outcome, stop_reason, input_tokens, "
                            "output_tokens FROM calls ORDER BY id").fetchall()
    finally:
        conn.close()


def test_rewrites_and_answers_share_one_limit_that_survives_a_restart(path):
    fake, limits = FakeClient(), Limits(daily_calls=3)
    client = LimitedClient(fake, UsageLog(path), limits, "web")
    client.for_purpose("rewrite").messages.create(**REQUEST)
    client.messages.create(**REQUEST)

    restarted = LimitedClient(fake, UsageLog(path), limits, "ask")
    assert restarted.calls_left() == 1
    restarted.messages.create(**REQUEST)
    with pytest.raises(CallLimitError, match="3 of 3"):
        restarted.messages.create(**REQUEST)
    assert len(fake.requests) == 3
    assert [row[:2] for row in rows(path)] == [("web", "rewrite"), ("web", "answer"), ("ask", "answer")]


def test_the_limit_resets_the_next_day(path):
    day = [date(2026, 12, 11)]
    client = LimitedClient(FakeClient(), UsageLog(path, today=lambda: day[0]), Limits(1), "web")
    client.create(**REQUEST)
    assert client.calls_left() == 0
    day[0] = date(2026, 12, 12)
    assert client.calls_left() == 1


def test_failed_calls_count_and_are_not_repeated(path):
    fake = FakeClient(error=TimeoutError("My secret question"))
    client = LimitedClient(fake, UsageLog(path), Limits(5), "web")
    with pytest.raises(TimeoutError):
        client.create(**REQUEST)
    assert len(fake.requests) == 1 and client.calls_left() == 4
    assert rows(path)[0][3] == "TimeoutError"


def test_the_log_has_tokens_but_no_text(path):
    LimitedClient(FakeClient(), UsageLog(path), Limits(5), "web").create(**REQUEST)
    assert rows(path) == [("web", "answer", "claude-haiku-5-5", "ok", "end_turn", 120, 30)]
    assert b"secret question" not in path.read_bytes()


def test_output_tokens_are_capped(path):
    fake = FakeClient()
    client = LimitedClient(fake, UsageLog(path), Limits(5, output_tokens=900), "web")
    client.create(**REQUEST)
    client.create(**{**REQUEST, "max_tokens": 100})
    assert [r["max_tokens"] for r in fake.requests] == [900, 100]


def test_no_call_without_a_usable_log(path):
    path.parent.mkdir()
    path.write_text("this is not a database, but long enough to be recognised as broken " * 50)
    fake = FakeClient()
    with pytest.raises(CallLimitError, match="no paid call was made"):
        LimitedClient(fake, UsageLog(path), Limits(5), "web").create(**REQUEST)
    assert fake.requests == []


def test_a_task_that_does_not_fit_is_refused_up_front(path):
    client = LimitedClient(FakeClient(), UsageLog(path), Limits(3), "eval")
    client.require_calls(3)
    with pytest.raises(CallLimitError, match="this needs 4"):
        client.require_calls(4)


def test_limits_come_from_the_environment():
    assert read_limits({}) == Limits(20, 4000)
    assert read_limits({"INSURANCE_BOT_DAILY_CALLS": "0", "INSURANCE_BOT_MAX_OUTPUT_TOKENS": " 900 "}) == Limits(0, 900)


@pytest.mark.parametrize("value", ["many", "-1", "2.5"])
def test_a_mistyped_limit_stops_everything(value):
    with pytest.raises(RuntimeError, match="INSURANCE_BOT_DAILY_CALLS"):
        read_limits({"INSURANCE_BOT_DAILY_CALLS": value})


def test_the_real_client_never_retries(monkeypatch):
    anthropic = pytest.importorskip("anthropic")
    created = {}
    monkeypatch.setattr(anthropic, "Anthropic", lambda **options: created.update(options))
    monkeypatch.delenv("INSURANCE_BOT_DAILY_CALLS", raising=False)
    llm.make_client("web")
    assert created["max_retries"] == 0


def test_a_lazy_client_is_created_once_and_never_costs_a_call_by_failing(monkeypatch, tmp_path):
    from insurance_bot import llm

    created = []

    def create():
        created.append(1)
        if len(created) == 1:
            raise RuntimeError("no credentials")
        return SimpleNamespace(messages="messages")

    monkeypatch.setattr(llm, "_anthropic_client", create)
    client = llm.make_client("web", path=tmp_path / "u.sqlite", lazy=True)
    before = client.calls_left()
    assert created == []
    with pytest.raises(RuntimeError, match="no credentials"):
        client.create(model="m", max_tokens=1)
    assert client.calls_left() == before
    client.warm_up()
    client.warm_up()
    assert len(created) == 2
