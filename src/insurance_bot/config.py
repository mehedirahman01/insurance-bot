"""Runtime settings read from environment variables (and an optional .env file)."""

import os
import re
from collections.abc import Iterable, Mapping, MutableMapping
from pathlib import Path
from urllib.parse import unquote


def parse_env_lines(lines: Iterable[str]) -> dict[str, str]:
    """Parses ``KEY=value`` lines from a .env file.

    Blank lines and ``#`` comments are skipped. Surrounding single or
    double quotes around a value are removed.

    Args:
        lines: Lines of a .env file.

    Returns:
        The variables found, in file order.
    """
    values: dict[str, str] = {}
    for line in lines:
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.removeprefix("export ").strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        if key:
            values[key] = value
    return values


def load_env_file(path: Path = Path(".env"), environ: MutableMapping[str, str] = os.environ) -> None:
    """Adds variables from a .env file without overriding ones already set.

    Args:
        path: The .env file; missing files are ignored.
        environ: Environment to update (``os.environ`` by default).
    """
    if not path.is_file():
        return
    with path.open(encoding="utf-8") as lines:
        for key, value in parse_env_lines(lines).items():
            environ.setdefault(key, value)


def database_url(environ: Mapping[str, str] = os.environ) -> str:
    """Returns the PostgreSQL connection URL from ``DATABASE_URL``.

    Args:
        environ: Environment to read (``os.environ`` by default).

    Returns:
        A URL like ``postgresql://user:pass@localhost:5433/insurance_bot``.

    Raises:
        RuntimeError: If ``DATABASE_URL`` is not set. The message says how to fix it.
    """
    url = environ.get("DATABASE_URL", "").strip()
    if not url:
        raise RuntimeError(
            "DATABASE_URL is not set. Run: cp .env.example .env  (then edit the password), "
            "or export DATABASE_URL=postgresql://user:password@localhost:5433/insurance_bot"
        )
    return url


SECRET_VARIABLES = ("DATABASE_URL", "POSTGRES_PASSWORD", "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")


def redact_secrets(text: str, environ: Mapping[str, str] = os.environ) -> str:
    """Removes credentials from text before it is printed.

    Args:
        text: For example an error message.
        environ: Environment holding the secrets (``os.environ`` by default).

    Returns:
        The text with known secrets, URL passwords and Anthropic keys replaced
        by ``***``.
    """
    secrets = {environ.get(name, "").strip() for name in SECRET_VARIABLES}
    url_password = re.search(r"://[^:/@\s]*:(.+)@", environ.get("DATABASE_URL", ""))
    if url_password:
        secrets |= {url_password[1], unquote(url_password[1])}
    for secret in sorted(secrets, key=len, reverse=True):
        if len(secret) >= 4:  # shorter values would blank out ordinary words
            text = text.replace(secret, "***")
    text = re.sub(r"(://[^:/@\s]*):[^@\s]+@", r"\1:***@", text)
    return re.sub(r"sk-ant-[\w-]+", "***", text)
