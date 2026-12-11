"""Command line for asking one question and getting a cited answer.

Run from the project root (PostgreSQL running, passages loaded and embedded):

    python -m insurance_bot.ask "Who counts as a close relative for care leave?" --insurer tk
    python -m insurance_bot.ask "Wer zählt bei der Pflegezeit als naher Angehöriger?" --insurer tk
    python -m insurance_bot.ask "Pflegekurs Kosten" --insurer tk --lang de
"""

import argparse
import sys
from collections.abc import Callable
from contextlib import closing

import psycopg
from pydantic import BaseModel

from insurance_bot import llm
from insurance_bot.ask.answer import DEFAULT_ANSWER_MODEL, make_claude_answerer, render_answer
from insurance_bot.ask.errors import AskError, describe_api_error
from insurance_bot.ask.language import LANGUAGES, detect_language
from insurance_bot.ask.pipeline import AskResult, PageReader, Searcher, answer_question
from insurance_bot.ask.queries import QUERY_INSTRUCTIONS, SearchQueries, clean_queries
from insurance_bot.config import database_url, load_env_file, redact_secrets
from insurance_bot.eval.rewrite import DEFAULT_REWRITE_MODEL, make_claude_rewriter
from insurance_bot.eval.rewrite import MAX_TOKENS as REWRITE_TOKENS
from insurance_bot.index import db
from insurance_bot.index.__main__ import make_embedder, search_rows
from insurance_bot.index.hybrid import read_pages
from insurance_bot.index.embeddings import DEFAULT_MODEL_ID, Embedder
from insurance_bot.insurers import INSURERS

CALLS_PER_QUESTION = 2  # one rewrite, one answer
EXIT_OK, EXIT_FAILED, EXIT_USAGE = 0, 1, 2


def make_client(command: str = "ask") -> llm.LimitedClient:
    """Creates the Claude client used for rewriting and answering.

    Args:
        command: The command's name, for the usage log.

    Returns:
        A client with a daily call limit (see ``llm.py``).

    Raises:
        AskError: If the SDK is missing or the client can't be created.
    """
    try:
        return llm.make_client(command)
    except RuntimeError as error:
        raise AskError(AskError.API, str(error)) from error
    except Exception as error:
        raise AskError(AskError.API, describe_api_error(error)) from error


def connect_database() -> psycopg.Connection:
    """Opens the database from ``DATABASE_URL``.

    Returns:
        An open connection.

    Raises:
        AskError: If the URL is missing or invalid, or the server can't be reached.
    """
    try:
        return db.connect(database_url())
    except psycopg.ProgrammingError as error:  # its text can quote the whole URL
        raise AskError(AskError.DATABASE, "DATABASE_URL is not a valid PostgreSQL URL. "
                       "Compare it with .env.example.") from error
    except (RuntimeError, psycopg.Error) as error:
        raise AskError(AskError.DATABASE, str(error)) from error


class _LabelledEmbedder:
    """Wraps an embedder so its failures are not mistaken for database failures."""

    def __init__(self, embedder: Embedder):
        self._embedder = embedder

    @property
    def model_id(self) -> str:
        return self._embedder.model_id

    @property
    def dimensions(self) -> int:
        return self._embedder.dimensions

    def embed_passages(self, texts):
        return self._embedder.embed_passages(texts)

    def embed_query(self, text: str) -> list[float]:
        try:
            return self._embedder.embed_query(text)
        except Exception as error:  # missing package, failed download, model errors
            raise AskError(AskError.EMBEDDING, f"Could not embed the search query: {error}") from error


def make_searcher(conn: psycopg.Connection, embedder: Embedder, mode: str = "hybrid") -> Searcher:
    """Creates the search step.

    Args:
        conn: An open connection.
        embedder: The model that embedded the passages.
        mode: ``"hybrid"``, ``"vector"`` or ``"keyword"``.

    Returns:
        A function from query, insurer and limit to rows. It raises
        ``AskError`` for database and embedding failures.
    """
    labelled = _LabelledEmbedder(embedder)

    def search(query: str, insurer_id: str, limit: int) -> list[dict]:
        try:
            rows, detail = search_rows(conn, query, insurer_id, limit, mode, labelled)
        except psycopg.errors.UndefinedTable as error:
            raise AskError(AskError.DATABASE, "The index is empty. Run: python -m "
                           "insurance_bot.index load, then embed.") from error
        except (RuntimeError, psycopg.Error) as error:
            raise AskError(AskError.DATABASE, str(error)) from error
        if not rows:
            print(f"Note: no searchable {insurer_id} passages ({detail}). If the index should "
                  "have some, run python -m insurance_bot.index load, then embed.", file=sys.stderr)
        return rows

    return search


def make_query_rewriter(client, model: str, *, instructions: str = QUERY_INSTRUCTIONS,
                        output: type[BaseModel] = SearchQueries, clean=clean_queries,
                        max_tokens: int = REWRITE_TOKENS) -> Callable[[str], list[str]]:
    """Creates the step that writes the German search queries.

    Args:
        client: An Anthropic client.
        model: Claude model ID.
        instructions: The system prompt.
        output: The structured output Claude must return.
        clean: Turns the output's JSON into the result.
        max_tokens: Most output tokens, thinking included.

    Returns:
        A function from question to what ``clean`` returns, by default German
        queries. It raises ``AskError`` if the call fails.
    """
    rewriter = make_claude_rewriter(model, client=client, instructions=instructions,
                                    schema=output.model_json_schema(), clean=clean,
                                    max_tokens=max_tokens)

    def rewrite(question: str) -> list[str]:
        try:
            return rewriter(question)
        except (RuntimeError, ValueError) as error:
            cause = error.__cause__
            message = describe_api_error(cause) if cause else str(error)
            raise AskError(AskError.REWRITE, message) from error

    return rewrite


def require_budget(client) -> None:
    """Refuses a question whose two calls don't both fit, so no rewrite is paid for in vain."""
    try:
        llm.require_calls(client, CALLS_PER_QUESTION)
    except llm.CallLimitError as error:
        raise AskError(AskError.API, str(error)) from error


def make_page_reader(conn: psycopg.Connection) -> PageReader:
    """Creates the step that reads whole pages; its failures become ``AskError``."""

    def read(urls: list[str], insurer_id: str) -> list[dict]:
        try:
            return read_pages(conn, urls, insurer_id)
        except psycopg.Error as error:
            raise AskError(AskError.DATABASE, str(error)) from error

    return read


def make_ask(conn: psycopg.Connection, client, embedder: Embedder, *, rewrite_model: str,
             answer_model: str) -> Callable[[str, str, str], AskResult]:
    """Connects the ask pipeline to the database and Claude.

    The evaluation runner uses this too, so it measures the same pipeline.

    Args:
        conn: An open connection.
        client: An Anthropic client.
        embedder: The model that embedded the passages.
        rewrite_model: Claude model ID for the German search query.
        answer_model: Claude model ID for the answer.

    Returns:
        A function from question, insurer and language to the result. It
        raises ``AskError`` if a stage fails.
    """
    rewrite = make_query_rewriter(llm.for_purpose(client, "rewrite"), rewrite_model)
    search = make_searcher(conn, embedder)
    answer = make_claude_answerer(client, answer_model)

    read = make_page_reader(conn)

    def ask(question: str, insurer_id: str, language: str) -> AskResult:
        require_budget(client)
        return answer_question(question, insurer_id, language,
                               rewrite=rewrite, search=search, answer=answer,
                               read_pages=read)

    return ask


def insurer_problem(insurer_id: str | None) -> str | None:
    """Checks the insurer choice.

    Args:
        insurer_id: The value of ``--insurer``, or None.

    Returns:
        What is wrong and how to fix it, or None if the insurer is supported.
    """
    if insurer_id in INSURERS:
        return None
    available = ", ".join(sorted(INSURERS))
    problem = f"Insurer '{insurer_id}' is not supported." if insurer_id else "No insurer selected."
    return f"{problem} Available insurers: {available}. Select one with --insurer, e.g. --insurer tk"


def format_details(result: AskResult, language: str) -> str:
    """Describes retrieval for ``--verbose``.

    Args:
        result: The pipeline result.
        language: The answer language.

    Returns:
        Multi-line text with the search query and every retrieved passage.
    """
    lines = [f"Language: {language}", f"Search query: {result.search_query}", "Retrieved:"]
    lines += [f"  {p.citation_id}  {p.score:.3f}  {p.chunk_id}  {p.heading}" for p in result.passages]
    return "\n".join(lines)


def show(result: AskResult, language: str, args: argparse.Namespace) -> None:
    """Prints one result, with retrieval details on stderr if ``--verbose`` was given."""
    if args.verbose:
        print(format_details(result, language) + "\n", file=sys.stderr)
    print(render_answer(result.statements, result.unresolved, language, args.insurer.upper(),
                        result.follow_up))


def read_reply(language: str) -> str:
    """Lets the user answer a follow-up question; returns an empty string if they skip it."""
    prompt = "\nYour reply (Enter to skip): " if language == "en" else "\nIhre Antwort (Enter zum Überspringen): "
    try:
        return input(prompt).strip()
    except EOFError:
        return ""


def add_reply(question: str, follow_up: str, reply: str) -> str:
    """Combines a question with the reply to its follow-up, so it can be asked again."""
    return f"{question}\n{follow_up}\n{reply}"


def build_parser() -> argparse.ArgumentParser:
    """Defines the command line options."""
    parser = argparse.ArgumentParser(
        prog="python -m insurance_bot.ask",
        description="Ask a question in English or German and get an answer with sources.")
    parser.add_argument("question", nargs="?", default="", help="your question, in quotes")
    parser.add_argument("--insurer", type=str.lower, help=f"one of: {', '.join(sorted(INSURERS))}")
    parser.add_argument("--lang", choices=LANGUAGES,
                        help="question and answer language (default: detected from the question)")
    parser.add_argument("--answer-model", default=DEFAULT_ANSWER_MODEL,
                        help=f"Claude model for the answer (default: {DEFAULT_ANSWER_MODEL})")
    parser.add_argument("--rewrite-model", default=DEFAULT_REWRITE_MODEL,
                        help=f"Claude model for the German search query (default: {DEFAULT_REWRITE_MODEL})")
    parser.add_argument("--model", default=DEFAULT_MODEL_ID, help="embedding model")
    parser.add_argument("--verbose", action="store_true",
                        help="also show the search query and retrieved passages (on stderr)")
    return parser


def usage_error(message: str) -> int:
    """Prints a problem with the input to stderr.

    Args:
        message: What is wrong and how to fix it.

    Returns:
        The usage exit code.
    """
    print(message, file=sys.stderr)
    return EXIT_USAGE


def main(argv: list[str] | None = None, *, embedder_factory=make_embedder,
         client_factory=make_client, connect=connect_database) -> int:
    """Answers one question from the command line.

    Args:
        argv: Arguments without the program name; defaults to ``sys.argv[1:]``.
        embedder_factory: Builds the embedder from a model ID (tests pass a fake).
        client_factory: Builds the Anthropic client (tests pass a fake).
        connect: Opens the database connection (tests pass a fake).

    Returns:
        0 for an answer or insufficient evidence, 1 if a stage failed, 2 if
        the question, insurer or language needs fixing.
    """
    args = build_parser().parse_args(argv)
    question = args.question.strip()
    if not question:
        return usage_error('The question is empty. Example: python -m insurance_bot.ask '
                           '"Who counts as a close relative for care leave?" --insurer tk')
    problem = insurer_problem(args.insurer)
    if problem:
        return usage_error(problem)
    language = args.lang or detect_language(question)
    if language is None:
        return usage_error(
            "Could not tell whether the question is English or German. Rerun with --lang en or "
            "--lang de.\nFrage nicht eindeutig als Englisch oder Deutsch erkannt. Bitte mit "
            "--lang en oder --lang de wiederholen.")

    load_env_file()
    try:
        with closing(connect()) as conn:
            ask = make_ask(conn, client_factory(), embedder_factory(args.model),
                           rewrite_model=args.rewrite_model, answer_model=args.answer_model)
            result = ask(question, args.insurer, language)
            show(result, language, args)
            if result.follow_up and sys.stdin.isatty():
                reply = read_reply(language)
                if reply:
                    combined = add_reply(question, result.follow_up, reply)
                    show(ask(combined, args.insurer, language), language, args)
    except AskError as error:
        print(redact_secrets(str(error)), file=sys.stderr)
        return EXIT_FAILED

    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
