"""Runtime settings read from environment variables (and an optional .env file)."""

import os
from collections.abc import Iterable, Mapping, MutableMapping
from pathlib import Path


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
