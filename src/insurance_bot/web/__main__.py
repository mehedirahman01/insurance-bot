"""Starts the chat page on this computer.

Run from the project root (PostgreSQL running, passages loaded and embedded):

    python -m insurance_bot.web --live    # live chat with Claude (50 paid calls a day by default)
    python -m insurance_bot.web           # free source search only, no paid call possible
"""

import argparse
import contextlib
import io
import os
import sys
import threading
from contextlib import closing
from pathlib import Path
from urllib.parse import urlsplit
from socketserver import TCPServer, ThreadingMixIn
from wsgiref.simple_server import WSGIRequestHandler, WSGIServer

import psycopg

from insurance_bot import llm
from insurance_bot.ask.__main__ import (
    connect_database,
    make_page_reader,
    make_query_rewriter,
    make_searcher,
    require_budget,
)
from insurance_bot.ask.answer import make_claude_answerer
from insurance_bot.ask.conversation import (
    CHAT_QUERY_INSTRUCTIONS,
    MAX_ANSWER_TOKENS,
    MAX_REWRITE_TOKENS,
    ChatQueries,
    ChatResult,
    Turn,
    answer_message,
    parse_plan,
)
from insurance_bot.ask.errors import AskError, describe_api_error
from insurance_bot.ask.local_search import search_sources
from insurance_bot.config import database_url, load_env_file, redact_secrets
from insurance_bot.eval.rewrite import DEFAULT_REWRITE_MODEL
from insurance_bot.index import db
from insurance_bot.index.__main__ import make_embedder
from insurance_bot.index.embeddings import DEFAULT_MODEL_ID, Embedder
from insurance_bot.web.app import make_app
from insurance_bot.web.chat import DEMO_MODEL, Backend

HOST = "127.0.0.1"  # only reachable from this computer
DEFAULT_PORT = 8000
MODEL_VARIABLE = "INSURANCE_BOT_DEMO_MODEL"
# The chat's budget is separate from the one of ask and the evaluation.
WEB_CALLS_VARIABLE = "INSURANCE_BOT_WEB_DAILY_CALLS"
WEB_DEFAULT_CALLS = 50
WEB_USAGE_VARIABLE = "INSURANCE_BOT_WEB_USAGE_PATH"
WEB_USAGE_IN_DATABASE = "postgres"  # this value keeps the log in the index's database instead
WEB_USAGE_PATH = Path("data/web_usage.sqlite")
INSURER = "tk"


class _Server(ThreadingMixIn, WSGIServer):
    """Handles each request in its own thread, so a slow answer doesn't block the page."""

    daemon_threads = True

    def server_bind(self):
        TCPServer.server_bind(self)  # skips a name lookup that can take seconds on macOS
        self.server_name, self.server_port = HOST, self.server_address[1]
        self.setup_environ()


class _QuietHandler(WSGIRequestHandler):
    """Doesn't print a line per request."""

    def log_message(self, format, *args):
        pass


class _LockedEmbedder:
    """Lets one request at a time use the embedding model."""

    def __init__(self, embedder: Embedder):
        self._embedder, self._lock = embedder, threading.Lock()
        self.model_id, self.dimensions = embedder.model_id, embedder.dimensions

    def embed_passages(self, texts):
        with self._lock:
            return self._embedder.embed_passages(texts)

    def embed_query(self, text: str) -> list[float]:
        with self._lock:
            return self._embedder.embed_query(text)


def quiet_model_loading(environ=os.environ) -> None:
    """Turns off the embedding model's progress bars and, if it is already downloaded, its
    online update check. Must run before the model's libraries are imported."""
    environ.setdefault("HF_HUB_DISABLE_PROGRESS_BARS", "1")
    environ.setdefault("TRANSFORMERS_VERBOSITY", "error")
    environ.setdefault("TOKENIZERS_PARALLELISM", "false")
    home = Path(environ.get("HF_HOME", Path.home() / ".cache" / "huggingface"))
    if (home / "hub" / f"models--{DEFAULT_MODEL_ID.replace('/', '--')}").is_dir():
        environ.setdefault("HF_HUB_OFFLINE", "1")


def load_model(embedder: Embedder) -> None:
    """Loads the embedding model now, so the first question is fast.

    Args:
        embedder: The embedding model.

    Raises:
        AskError: If it can't be loaded.
    """
    try:
        with contextlib.redirect_stderr(io.StringIO()):  # loading bars
            embedder.embed_query("Test")
    except Exception as error:
        raise AskError(AskError.EMBEDDING, f"Could not load the search model: {error}") from error


def check_index(connect) -> int:
    """Counts the searchable passages.

    Args:
        connect: Opens a database connection.

    Returns:
        The number of passages.

    Raises:
        AskError: If the database can't be reached or is empty.
    """
    with closing(connect()) as conn:
        try:
            count = db.count_passages(conn, INSURER)
        except psycopg.errors.UndefinedTable:
            count = 0
    if not count:
        raise AskError(AskError.DATABASE, "The index is empty. Run: python -m "
                       "insurance_bot.index load, then embed.")
    return count


def make_web_client(environ=os.environ, *, lazy: bool = False) -> llm.LimitedClient:
    """Creates the chat's Claude client, with its own daily budget and usage log.

    Args:
        environ: Environment with the optional ``INSURANCE_BOT_WEB_*`` settings. With
            ``INSURANCE_BOT_WEB_USAGE_PATH=postgres`` the budget lives in the ``DATABASE_URL``
            database, so containers that are replaced keep it.
        lazy: Load the Claude SDK on first use instead of now.

    Returns:
        A client with limits, a usage log and no automatic retries.

    Raises:
        AskError: If the SDK is missing, a limit is not a number or the client can't be made.
    """
    setting = environ.get(WEB_USAGE_VARIABLE, "").strip()
    log = llm.PostgresUsageLog(lambda: db.connect(database_url(environ))) \
        if setting == WEB_USAGE_IN_DATABASE else None
    try:
        return llm.make_client("web", path=Path(setting or WEB_USAGE_PATH), variable=WEB_CALLS_VARIABLE,
                               default_calls=WEB_DEFAULT_CALLS, log=log, lazy=lazy)
    except RuntimeError as error:
        raise AskError(AskError.API, str(error)) from error
    except Exception as error:
        raise AskError(AskError.API, describe_api_error(error)) from error


def make_backend(connect, embedder: Embedder, client=None, model: str = DEMO_MODEL) -> Backend:
    """Connects the chat page to the index and, if wanted, Claude.

    Args:
        connect: Opens a database connection; called for every message.
        embedder: The embedding model.
        client: The limited Claude client, or None to keep live answers off.
        model: The model for answers. Query rewriting always uses Haiku.

    Returns:
        The backend for ``make_app``.
    """

    def search(question: str, language: str) -> list[dict]:
        with closing(connect()) as conn:
            return search_sources(question, INSURER, language,
                                  by_meaning=make_searcher(conn, embedder, "vector"),
                                  hybrid=make_searcher(conn, embedder, "hybrid"))

    warm = threading.Event()

    def warm_up() -> None:
        if not warm.is_set():
            load_model(embedder)
            if isinstance(client, llm.LimitedClient):
                client.warm_up()
            warm.set()

    if client is None:
        return Backend(search, warm_up=warm_up)

    plan = make_query_rewriter(llm.for_purpose(client, "rewrite"), DEFAULT_REWRITE_MODEL,
                               instructions=CHAT_QUERY_INSTRUCTIONS, output=ChatQueries,
                               clean=parse_plan, max_tokens=MAX_REWRITE_TOKENS)
    one_at_a_time = threading.Lock()  # two answers at once could both pass the budget check

    def answer(message: str, history: list[Turn], language: str) -> ChatResult:
        with one_at_a_time, closing(connect()) as conn:
            require_budget(client)
            return answer_message(
                message, history, INSURER, language, plan=plan,
                search=make_searcher(conn, embedder), read_pages=make_page_reader(conn),
                make_answerer=lambda instructions: make_claude_answerer(
                    client, model, instructions=instructions, max_tokens=MAX_ANSWER_TOKENS))

    return Backend(search, answer, client.calls_left, warm_up=warm_up)


def prepare(connect, embedder_factory, client_factory, live: bool,
            preload: bool = True) -> tuple[Backend, int, str]:
    """Checks the index, loads the search model and, if live, creates the Claude client.

    Args:
        connect: Opens the database.
        embedder_factory: Builds the embedder from a model ID.
        client_factory: Builds the Claude client; only called if ``live``.
        live: Whether Claude may answer.
        preload: Load the search model now. If not, the page's ``/api/ready`` request or
            the first search loads it.

    Returns:
        The backend, the number of passages and the answer model.

    Raises:
        AskError: If the database, the model or the client can't be used.
    """
    passages = check_index(connect)
    embedder = _LockedEmbedder(embedder_factory(DEFAULT_MODEL_ID))
    if preload:
        print("Loading the search model. This takes a few seconds.", flush=True)
        load_model(embedder)
    model = os.environ.get(MODEL_VARIABLE, "").strip() or DEMO_MODEL
    client = client_factory() if live else None
    return make_backend(connect, embedder, client, model), passages, model


def describe(backend: Backend, passages: int, model: str) -> str:
    """Says how the chat was started, for the terminal or the server log."""
    lines = [f"Index:     {passages} {INSURER.upper()} passages"]
    if backend.answer:
        lines.append(f"Answers:   LIVE with {model}, {backend.calls_left()} Claude calls left today "
                     f"(2 per answer, {WEB_CALLS_VARIABLE})")
    else:
        lines.append("Answers:   off. Source search is free. Restart with --live for Claude answers.")
    return "\n".join(lines)


def make_server(backend: Backend, port: int, public_host: str = "") -> WSGIServer:
    """Creates the web server.

    Args:
        backend: From ``make_backend``.
        port: The port, or 0 for any free one.
        public_host: The host name of an HTTPS tunnel to this server, such as
            ``abc.trycloudflare.com``, or an empty string. Its address is accepted too.

    Returns:
        A server that is listening, ready for ``serve_forever``.

    Raises:
        OSError: If the port is taken.
    """
    server = _Server((HOST, port), _QuietHandler)
    port = server.server_address[1]
    hosts = {f"{HOST}:{port}", f"localhost:{port}"}
    origins = {f"http://{host}" for host in hosts}
    if public_host:
        hosts.add(public_host)
        origins.add(f"https://{public_host}")
    server.set_app(make_app(backend, frozenset(hosts), frozenset(origins)))
    return server


def public_host(url: str) -> str:
    """Reads the host name from ``--public-url``.

    Args:
        url: An HTTPS address such as ``https://abc.trycloudflare.com``, or an empty string.

    Returns:
        The host name, or an empty string.

    Raises:
        ValueError: If the address is not a plain HTTPS address.
    """
    if not url:
        return ""
    parts = urlsplit(url.strip())
    if parts.scheme != "https" or not parts.hostname or parts.port or parts.path.strip("/") \
            or parts.query or parts.username:
        raise ValueError(f"--public-url must look like https://abc.trycloudflare.com, not {url!r}.")
    return parts.hostname


def main(argv: list[str] | None = None, *, connect=connect_database, embedder_factory=make_embedder,
         client_factory=make_web_client) -> int:
    """Runs the chat page until Ctrl+C.

    Args:
        argv: Arguments without the program name.
        connect: Opens the database (tests pass a fake).
        embedder_factory: Builds the embedder from a model ID (tests pass a fake).
        client_factory: Builds the Claude client; only called with ``--live``.

    Returns:
        0 after Ctrl+C, 1 if the page could not start.
    """
    parser = argparse.ArgumentParser(prog="python -m insurance_bot.web",
                                     description="Chat page on this computer. Source search is free.")
    parser.add_argument("--live", action="store_true",
                        help="let Claude answer (uses your API credit, 50 calls a day by default)")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help=f"default: {DEFAULT_PORT}")
    parser.add_argument("--public-url", default="",
                        help="HTTPS address of a tunnel to this page, e.g. https://abc.trycloudflare.com")
    args = parser.parse_args(argv)
    try:
        tunnel = public_host(args.public_url)
    except ValueError as error:
        parser.error(str(error))

    load_env_file()
    quiet_model_loading()
    try:
        backend, passages, model = prepare(connect, embedder_factory, client_factory, args.live)
        server = make_server(backend, args.port, tunnel)
    except OSError as error:
        print(f"Could not open port {args.port} ({error.strerror}). Is the chat page already "
              f"running? Otherwise try --port {args.port + 1}", file=sys.stderr)
        return 1
    except Exception as error:  # AskError, CallLimitError and others, with their own explanation
        print(redact_secrets(str(error)), file=sys.stderr)
        return 1

    print(f"\nChat page: http://localhost:{server.server_address[1]}\n"
          + (f"Tunnel:    https://{tunnel}\n" if tunnel else "")
          + f"{describe(backend, passages, model)}\nStop with Ctrl+C.", flush=True)
    with server, contextlib.suppress(KeyboardInterrupt):
        server.serve_forever()
    return 0


if __name__ == "__main__":
    sys.exit(main())
