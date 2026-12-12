"""The only door to the paid Claude API: spending limits and a usage log.

Every command that calls Claude gets its client from ``make_client``. The client

  - refuses calls beyond a daily limit (rewrites and answers count alike),
  - caps the output tokens of every request,
  - never retries by itself, because each retry could be billed, and
  - records model and token counts, but no question or answer text.

The log is a small SQLite file, so the limit also holds after a restart. A hosted
chat whose containers come and go keeps it in PostgreSQL instead (``PostgresUsageLog``).
"""

import os
import sqlite3
import sys
import threading
from collections.abc import Callable, Mapping
from contextlib import closing
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path

USAGE_PATH = Path("data/api_usage.sqlite")
DAILY_CALLS_VARIABLE = "INSURANCE_BOT_DAILY_CALLS"
OUTPUT_TOKENS_VARIABLE = "INSURANCE_BOT_MAX_OUTPUT_TOKENS"
DEFAULT_DAILY_CALLS = 20
DEFAULT_OUTPUT_TOKENS = 4000
API_TIMEOUT_SECONDS = 120.0

USAGE_SCHEMA = """
CREATE TABLE IF NOT EXISTS calls (
    id            INTEGER PRIMARY KEY,
    day           TEXT NOT NULL,     -- local date, for the daily limit
    started_at    TEXT NOT NULL,
    command       TEXT NOT NULL,     -- ask, web, eval or benchmark
    purpose       TEXT NOT NULL,     -- rewrite or answer
    model         TEXT NOT NULL,
    outcome       TEXT NOT NULL,     -- started, ok, or the name of the error
    stop_reason   TEXT,
    input_tokens  INTEGER,
    output_tokens INTEGER
)
"""


class CallLimitError(Exception):
    """A paid call was refused before it was made. The message says why."""


@dataclass(frozen=True)
class Limits:
    """Spending limits.

    Attributes:
        daily_calls: Most Claude calls per local calendar day.
        output_tokens: Most output tokens per call, thinking included.
        variable: The environment variable that sets ``daily_calls``, for messages.
    """

    daily_calls: int = DEFAULT_DAILY_CALLS
    output_tokens: int = DEFAULT_OUTPUT_TOKENS
    variable: str = DAILY_CALLS_VARIABLE


def read_limits(environ: Mapping[str, str] = os.environ, variable: str = DAILY_CALLS_VARIABLE,
                default_calls: int = DEFAULT_DAILY_CALLS) -> Limits:
    """Reads the limits from environment variables.

    Args:
        environ: Environment to read.
        variable: The variable with the daily limit.
        default_calls: The daily limit if that variable is unset.

    Returns:
        The limits; defaults for variables that are unset or empty.

    Raises:
        RuntimeError: If a value is not a usable number. Guessing could spend money.
    """

    def number(name: str, default: int, minimum: int) -> int:
        text = environ.get(name, "").strip()
        try:
            value = int(text) if text else default
        except ValueError:
            value = minimum - 1
        if value < minimum:
            raise RuntimeError(f"{name} must be a whole number of at least {minimum}, "
                               f"but it is '{text}'. Fix it in .env.")
        return value

    return Limits(number(variable, default_calls, 0),
                  number(OUTPUT_TOKENS_VARIABLE, DEFAULT_OUTPUT_TOKENS, 1), variable)


class UsageLog:
    """Counts Claude calls per day in a SQLite file.

    Args:
        path: The file; created with its folder on first use.
        today: Returns the current local date (tests pass a fake).
    """

    def __init__(self, path: Path = USAGE_PATH, today: Callable[[], date] = date.today):
        self._path = path
        self._today = today

    def _open(self) -> sqlite3.Connection:
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            conn = sqlite3.connect(self._path, timeout=10, isolation_level=None)
            conn.execute(USAGE_SCHEMA)
            return conn
        except (OSError, sqlite3.Error) as error:  # without the log there is no limit
            raise CallLimitError(f"The usage log {self._path} can't be opened ({error}), so no "
                                 "paid call was made.") from error

    def calls_today(self) -> int:
        """Counts today's calls, including failed ones, which may have been billed."""
        with closing(self._open()) as conn:
            return self._count(conn)

    def _count(self, conn: sqlite3.Connection) -> int:
        return conn.execute("SELECT count(*) FROM calls WHERE day = ?",
                            (self._today().isoformat(),)).fetchone()[0]

    def start(self, limits: Limits, command: str, purpose: str, model: str) -> int:
        """Books one call before it is made.

        Checking and booking happen in one write transaction, so two
        processes can't both take the last call.

        Args:
            limits: The limits; its daily limit is checked.
            command: The command making the call.
            purpose: ``"rewrite"`` or ``"answer"``.
            model: Claude model ID.

        Returns:
            The log entry's ID for ``finish``.

        Raises:
            CallLimitError: If today's limit is used up or the log can't be written.
        """
        with closing(self._open()) as conn:
            try:
                conn.execute("BEGIN IMMEDIATE")
                used = self._count(conn)
                if used >= limits.daily_calls:
                    conn.execute("ROLLBACK")
                    raise CallLimitError(limit_message(used, limits))
                entry = conn.execute(
                    "INSERT INTO calls (day, started_at, command, purpose, model, outcome) "
                    "VALUES (?, ?, ?, ?, ?, 'started')",
                    (self._today().isoformat(), datetime.now().astimezone().isoformat("T", "seconds"),
                     command, purpose, model)).lastrowid
                conn.execute("COMMIT")
                return entry
            except sqlite3.Error as error:
                raise CallLimitError(f"The usage log {self._path} can't be written ({error}), so "
                                     "no paid call was made.") from error

    def finish(self, entry: int, outcome: str, stop_reason: str | None = None,
               input_tokens: int | None = None, output_tokens: int | None = None) -> None:
        """Adds the result of a call to its log entry.

        Args:
            entry: The ID from ``start``.
            outcome: ``"ok"`` or the name of the error.
            stop_reason: Why Claude stopped.
            input_tokens: All input tokens, cached ones included.
            output_tokens: Output tokens, thinking included.
        """
        with closing(self._open()) as conn:
            conn.execute("UPDATE calls SET outcome = ?, stop_reason = ?, input_tokens = ?, "
                         "output_tokens = ? WHERE id = ?",
                         (outcome, stop_reason, input_tokens, output_tokens, entry))


POSTGRES_USAGE_SCHEMA = """
CREATE TABLE IF NOT EXISTS usage_days (
    day  date PRIMARY KEY,            -- Berlin date, for the daily limit
    used integer NOT NULL             -- calls booked that day, failed ones included
);
CREATE TABLE IF NOT EXISTS usage_calls (
    id            bigserial PRIMARY KEY,
    day           date NOT NULL,
    started_at    timestamptz NOT NULL DEFAULT now(),
    command       text NOT NULL,
    purpose       text NOT NULL,
    model         text NOT NULL,
    outcome       text NOT NULL,
    stop_reason   text,
    input_tokens  integer,
    output_tokens integer
)
"""
TODAY_SQL = "(now() AT TIME ZONE 'Europe/Berlin')::date"


class PostgresUsageLog:
    """Counts Claude calls per day in PostgreSQL, for containers that keep no files.

    Every container and every restart sees the same count. A call is booked by one
    ``UPDATE`` of the day's counter that only succeeds below the limit, so concurrent
    requests can never book more calls than the limit allows.

    Args:
        connect: Opens a new database connection (``psycopg``); it is closed after use.
    """

    def __init__(self, connect: Callable[[], object]):
        self._connect = connect
        self._ready = False

    def _open(self):
        try:
            conn = self._connect()
            if not self._ready:
                with conn.transaction():
                    conn.execute("SELECT pg_advisory_xact_lock(4711)")  # one CREATE at a time
                    conn.execute(POSTGRES_USAGE_SCHEMA)
                self._ready = True
            return conn
        except Exception as error:  # without the log there is no limit
            raise CallLimitError(f"The usage log in the database can't be opened "
                                 f"({type(error).__name__}), so no paid call was made.") from error

    def calls_today(self) -> int:
        """Counts today's calls, including failed ones, which may have been billed."""
        with closing(self._open()) as conn:
            row = conn.execute(f"SELECT used FROM usage_days WHERE day = {TODAY_SQL}").fetchone()
            return row[0] if row else 0

    def start(self, limits: Limits, command: str, purpose: str, model: str) -> int:
        """Books one call before it is made; see ``UsageLog.start``.

        Raises:
            CallLimitError: If today's limit is used up or the log can't be written.
        """
        with closing(self._open()) as conn:
            try:
                with conn.transaction():
                    conn.execute(f"INSERT INTO usage_days (day, used) VALUES ({TODAY_SQL}, 0) "
                                 "ON CONFLICT (day) DO NOTHING")
                    booked = conn.execute(
                        f"UPDATE usage_days SET used = used + 1 WHERE day = {TODAY_SQL} "
                        "AND used < %s RETURNING used", (limits.daily_calls,)).fetchone()
                    if booked is None:
                        used = conn.execute(
                            f"SELECT used FROM usage_days WHERE day = {TODAY_SQL}").fetchone()[0]
                        raise CallLimitError(limit_message(used, limits))
                    return conn.execute(
                        f"INSERT INTO usage_calls (day, command, purpose, model, outcome) "
                        f"VALUES ({TODAY_SQL}, %s, %s, %s, 'started') RETURNING id",
                        (command, purpose, model)).fetchone()[0]
            except CallLimitError:
                raise
            except Exception as error:
                raise CallLimitError(f"The usage log in the database can't be written "
                                     f"({type(error).__name__}), so no paid call was made.") from error

    def finish(self, entry: int, outcome: str, stop_reason: str | None = None,
               input_tokens: int | None = None, output_tokens: int | None = None) -> None:
        """Adds the result of a call to its log entry; see ``UsageLog.finish``."""
        with closing(self._open()) as conn, conn.transaction():
            conn.execute("UPDATE usage_calls SET outcome = %s, stop_reason = %s, input_tokens = %s, "
                         "output_tokens = %s WHERE id = %s",
                         (outcome, stop_reason, input_tokens, output_tokens, entry))


def limit_message(used: int, limits: Limits, needed: int = 1) -> str:
    """Explains why a call was refused."""
    need = f" and this needs {needed}" if needed > 1 else ""
    return (f"Daily limit: {used} of {limits.daily_calls} Claude calls are used today{need}. No paid call "
            f"was made. The count resets at midnight, or change {limits.variable} in .env.")


class LimitedClient:
    """An Anthropic client that keeps to the limits and logs every call.

    It offers ``messages.create``, the only part of the client this project uses.

    Args:
        client: The real client; tests pass a fake.
        log: The usage log.
        limits: Spending limits.
        command: Name of the running command, for the log.
        purpose: What the calls are for, for the log.
    """

    def __init__(self, client, log: UsageLog, limits: Limits, command: str, purpose: str = "answer"):
        self._client, self._log, self._limits = client, log, limits
        self._command, self._purpose = command, purpose
        self.messages = self

    def for_purpose(self, purpose: str) -> "LimitedClient":
        """Returns the same client with another purpose in the log."""
        return LimitedClient(self._client, self._log, self._limits, self._command, purpose)

    def warm_up(self) -> None:
        """Creates a client that was made with ``lazy``. Makes no call."""
        self._client.messages

    def calls_left(self) -> int:
        """Returns how many calls today's limit still allows."""
        return max(0, self._limits.daily_calls - self._log.calls_today())

    def require_calls(self, needed: int) -> None:
        """Checks that a whole task fits today's limit, before its first paid call.

        Args:
            needed: How many calls the task makes.

        Raises:
            CallLimitError: If fewer calls are left.
        """
        left = self.calls_left()
        if left < needed:
            raise CallLimitError(limit_message(self._limits.daily_calls - left, self._limits,
                                               needed))

    def create(self, **request):
        """Makes one call to Claude.

        Args:
            **request: Arguments for ``messages.create``.

        Returns:
            Claude's response.

        Raises:
            CallLimitError: If the limit is used up. Errors of the SDK pass through.
        """
        request["max_tokens"] = min(request["max_tokens"], self._limits.output_tokens)
        messages = self._client.messages  # a client that can't be created costs no call
        entry = self._log.start(self._limits, self._command, self._purpose,
                                request["model"])
        try:
            response = messages.create(**request)
        except BaseException as error:
            self._finish(entry, type(error).__name__)
            raise
        usage = getattr(response, "usage", None)
        counts = [getattr(usage, name, None) for name in
                  ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")]
        self._finish(entry, "ok", response.stop_reason,
                     sum(c or 0 for c in counts) if usage else None,
                     getattr(usage, "output_tokens", None))
        return response

    def _finish(self, entry: int, *result) -> None:
        try:
            self._log.finish(entry, *result)
        except Exception as error:  # the call is booked; keep the paid answer
            print(f"Note: token counts were not logged ({type(error).__name__}).", file=sys.stderr)


def require_calls(client, needed: int) -> None:
    """Runs ``LimitedClient.require_calls``; does nothing for a test's fake client."""
    if isinstance(client, LimitedClient):
        client.require_calls(needed)


def for_purpose(client, purpose: str):
    """Runs ``LimitedClient.for_purpose``; returns a test's fake client unchanged."""
    return client.for_purpose(purpose) if isinstance(client, LimitedClient) else client


class _LazyClient:
    """Creates the Anthropic client on first use, because importing the SDK takes seconds
    where files are slow to read, as on Cloud Run."""

    def __init__(self, create: Callable[[], object]):
        self._create, self._client, self._lock = create, None, threading.Lock()

    @property
    def messages(self):
        with self._lock:
            if self._client is None:
                self._client = self._create()
            return self._client.messages


def _anthropic_client():
    try:
        import anthropic
    except ImportError as error:
        raise RuntimeError("The anthropic package is not installed. Run: "
                           'python -m pip install -e ".[llm]"') from error
    return anthropic.Anthropic(timeout=API_TIMEOUT_SECONDS, max_retries=0)


def make_client(command: str, *, path: Path = USAGE_PATH, variable: str = DAILY_CALLS_VARIABLE,
                default_calls: int = DEFAULT_DAILY_CALLS, log=None,
                lazy: bool = False) -> LimitedClient:
    """Creates the Claude client for a command.

    Args:
        command: The command's name, for the usage log.
        path: The usage log. Commands with the same log share one budget.
        variable: The environment variable with the daily limit.
        default_calls: The daily limit if that variable is unset.
        log: A usage log to use instead of the file at ``path``, such as a ``PostgresUsageLog``.
        lazy: Import the SDK and check the credentials on first use instead of now.

    Returns:
        A client with limits, a usage log and no automatic retries.

    Raises:
        RuntimeError: If the SDK is missing or a limit is not a number. Errors
            of the SDK, such as missing credentials, pass through.
    """
    limits = read_limits(variable=variable, default_calls=default_calls)
    client = _LazyClient(_anthropic_client) if lazy else _anthropic_client()
    return LimitedClient(client, log or UsageLog(path), limits, command)
