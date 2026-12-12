"""Runs the chat on a server: behind Caddy (``compose.prod.yaml``) or on Cloud Run.

    python -m insurance_bot.web.production

Settings come from environment variables:

    INSURANCE_BOT_PUBLIC_HOST   the address reviewers open, e.g. insurance-bot.duckdns.org (required)
    INSURANCE_BOT_LIVE          1 to let Claude answer, 0 for free source search only (default 1)
    INSURANCE_BOT_LOGIN         "app" (default): the app asks for the reviewer login itself;
                                "proxy": a proxy in front, such as Caddy, already did;
                                "none": a public demo without login (the daily call limit still holds)
    REVIEWER_USER, REVIEWER_PASSWORD
                                the reviewer login, for INSURANCE_BOT_LOGIN=app
    PORT                        the port to listen on (default 8000; Cloud Run sets it)
    INSURANCE_BOT_WEB_DAILY_CALLS, INSURANCE_BOT_WEB_USAGE_PATH, INSURANCE_BOT_DEMO_MODEL
                                as for ``python -m insurance_bot.web``

Without a login, or ``INSURANCE_BOT_LOGIN=none`` said explicitly, it refuses to start, so the
demo can't go online unprotected by accident.
"""

import os
import re
import sys
from collections.abc import Mapping
from functools import partial

from insurance_bot.ask.__main__ import connect_database
from insurance_bot.config import redact_secrets
from insurance_bot.index.__main__ import make_embedder
from insurance_bot.web.__main__ import describe, make_web_client, prepare, quiet_model_loading
from insurance_bot.web.app import make_app, require_login

PORT = 8000
THREADS = 8
HOST_PATTERN = re.compile(r"[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+(:\d+)?")


def read_settings(environ: Mapping[str, str] = os.environ) -> tuple[str, bool]:
    """Reads the public address and whether Claude may answer.

    Args:
        environ: Environment to read.

    Returns:
        ``(public_host, live)``.

    Raises:
        RuntimeError: If a setting is missing or invalid.
    """
    host = environ.get("INSURANCE_BOT_PUBLIC_HOST", "").strip().lower()
    if not (HOST_PATTERN.fullmatch(host) or host == "localhost"):  # localhost: for a test on the Mac
        raise RuntimeError("Set INSURANCE_BOT_PUBLIC_HOST to the site's address without https://, "
                           f"for example insurance-bot.duckdns.org (it is '{host}').")
    live = environ.get("INSURANCE_BOT_LIVE", "1").strip()
    if live not in ("0", "1"):
        raise RuntimeError(f"INSURANCE_BOT_LIVE must be 0 or 1 (it is '{live}').")
    return host, live == "1"


def read_login(environ: Mapping[str, str] = os.environ) -> tuple[str, str] | None:
    """Reads who checks the reviewer login.

    Args:
        environ: Environment to read.

    Returns:
        ``(user, password)`` if the app must check it, or ``None`` if a proxy does or the
        demo is public.

    Raises:
        RuntimeError: If the setting is unknown or the login is missing.
    """
    mode = environ.get("INSURANCE_BOT_LOGIN", "app").strip()
    if mode in ("proxy", "none"):
        return None
    if mode != "app":
        raise RuntimeError(f"INSURANCE_BOT_LOGIN must be app, proxy or none (it is '{mode}').")
    user = environ.get("REVIEWER_USER", "").strip()
    password = environ.get("REVIEWER_PASSWORD", "").strip()
    if not user or len(password) < 12:
        raise RuntimeError("Set REVIEWER_USER and REVIEWER_PASSWORD (12 characters or more), "
                           "or INSURANCE_BOT_LOGIN=proxy if a proxy checks it, or none for a public demo.")
    return user, password


def read_port(environ: Mapping[str, str] = os.environ) -> int:
    """Reads the port to listen on (``PORT``, as Cloud Run sets it).

    Raises:
        RuntimeError: If it is not a port number.
    """
    text = environ.get("PORT", "").strip() or str(PORT)
    if not text.isdigit() or not 0 < int(text) < 65536:
        raise RuntimeError(f"PORT must be a port number (it is '{text}').")
    return int(text)


def main() -> int:
    """Starts the server; runs until the container stops.

    Returns:
        1 if it could not start.
    """
    quiet_model_loading()
    try:
        host, live = read_settings()
        login, port = read_login(), read_port()
        # The search model and the Claude SDK load after the page is open (``/api/ready``).
        backend, passages, model = prepare(connect_database, make_embedder,
                                           partial(make_web_client, lazy=True), live, preload=False)
        from waitress import serve
    except ImportError:
        print('Waitress is missing. Run: python -m pip install -e ".[web]"', file=sys.stderr)
        return 1
    except Exception as error:  # AskError, RuntimeError and others, with their own explanation
        print(redact_secrets(str(error)), file=sys.stderr)
        return 1
    app = make_app(backend, frozenset({host}), frozenset({f"https://{host}"}))
    if login:
        app = require_login(app, *login)
    print(f"Chat:      https://{host}\nLogin:     {'reviewer login' if login else os.environ.get('INSURANCE_BOT_LOGIN', 'app').strip()}\n"
          f"{describe(backend, passages, model)}", flush=True)
    serve(app, host="0.0.0.0", port=port, threads=THREADS, ident="",
          max_request_body_size=64_000, clear_untrusted_proxy_headers=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
