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

from insurance_bot.ask.answer import DEFAULT_ANSWER_MODEL, make_claude_answerer, render_answer
from insurance_bot.ask.errors import AskError, describe_api_error
from insurance_bot.ask.language import LANGUAGES, detect_language
from insurance_bot.ask.pipeline import AskResult, Searcher, answer_question
from insurance_bot.config import database_url, load_env_file, redact_secrets
from insurance_bot.eval.rewrite import DEFAULT_REWRITE_MODEL, make_claude_rewriter
from insurance_bot.index import db
from insurance_bot.index.__main__ import make_embedder, search_rows
from insurance_bot.index.embeddings import DEFAULT_MODEL_ID, Embedder
from insurance_bot.insurers import INSURERS

API_TIMEOUT_SECONDS = 120.0
EXIT_OK, EXIT_FAILED, EXIT_USAGE = 0, 1, 2


def make_client():
    """Creates the Anthropic client used for rewriting and answering.

    Returns:
        An ``anthropic.Anthropic`` client.

    Raises:
        AskError: If the SDK is missing or the client can't be created.
    """
    try:
        import anthropic
    except ImportError as error:
        raise AskError(AskError.API, "The anthropic package is not installed. Run: "
                       'python -m pip install -e ".[llm]"') from error
    try:
        return anthropic.Anthropic(timeout=API_TIMEOUT_SECONDS)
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


def make_searcher(conn: psycopg.Connection, embedder: Embedder) -> Searcher:
    """Creates the vector search step.

    Args:
        conn: An open connection.
        embedder: The model that embedded the passages.

    Returns:
        A function from query, insurer and limit to rows. It raises
        ``AskError`` for database and embedding failures.
    """
    labelled = _LabelledEmbedder(embedder)

    def search(query: str, insurer_id: str, limit: int) -> list[dict]:
        try:
            rows, detail = search_rows(conn, query, insurer_id, limit, "vector", labelled)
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


def make_query_rewriter(client, model: str) -> Callable[[str], str]:
    """Wraps the existing English-to-German rewriter with labelled errors.

    Args:
        client: An Anthropic client.
        model: Claude model ID.

    Returns:
        A function from English question to German query.
    """
    rewriter = make_claude_rewriter(model, client=client)

    def rewrite(question: str) -> str:
        try:
            return rewriter(question)
        except (RuntimeError, ValueError) as error:
            cause = error.__cause__
            message = describe_api_error(cause) if cause else str(error)
            raise AskError(AskError.REWRITE, message) from error

    return rewrite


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
            client = client_factory()
            result = answer_question(
                question, args.insurer, language,
                rewrite=make_query_rewriter(client, args.rewrite_model),
                search=make_searcher(conn, embedder_factory(args.model)),
                answer=make_claude_answerer(client, args.answer_model),
            )
    except AskError as error:
        print(redact_secrets(str(error)), file=sys.stderr)
        return EXIT_FAILED

    if args.verbose:
        print(format_details(result, language) + "\n", file=sys.stderr)
    print(render_answer(result.statements, result.unresolved, language, args.insurer.upper()))
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
