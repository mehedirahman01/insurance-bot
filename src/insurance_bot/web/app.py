"""The HTTP side of the chat page: routes, input checks and security headers.

``make_app`` returns a standard WSGI application, so it needs no web framework. On this
computer it runs on Python's built-in server, in the cloud on Waitress (``production.py``).
"""

import base64
import binascii
import hmac
import json
import sys
from pathlib import Path

from pydantic import ValidationError

from insurance_bot.ask.errors import AskError
from insurance_bot.config import redact_secrets
from insurance_bot.web.chat import Backend, ChatError, ChatMessage, handle, saved_examples, status

STATIC = Path(__file__).with_name("static")
FILES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/style.css": ("style.css", "text/css; charset=utf-8"),
}
MAX_BODY_BYTES = 16_000
HEADERS = [
    # The page may only load its own files and only talk to this server.
    ("Content-Security-Policy", "default-src 'none'; script-src 'self'; style-src 'self'; "
     "connect-src 'self'; img-src data:; base-uri 'none'; form-action 'none'; "
     "frame-ancestors 'none'"),
    ("X-Content-Type-Options", "nosniff"),
    ("Referrer-Policy", "same-origin"),
    ("Cache-Control", "no-store"),
]
REASONS = {200: "OK", 400: "Bad Request", 403: "Forbidden", 404: "Not Found",
           405: "Method Not Allowed", 413: "Content Too Large",
           415: "Unsupported Media Type", 500: "Internal Server Error", 503: "Service Unavailable"}


class _Refused(Exception):
    """A request that is answered with an error status."""

    def __init__(self, code: int, message: str):
        super().__init__(message)
        self.code = code


def make_app(backend: Backend, hosts: frozenset[str], origins: frozenset[str] | None = None):
    """Creates the web application.

    Args:
        backend: Search and, if switched on, Claude.
        hosts: Accepted ``Host`` headers, e.g. ``{"localhost:8000"}``.
        origins: Accepted ``Origin`` headers; by default ``http://`` and each host.

    Returns:
        A WSGI application.
    """
    origins = origins or frozenset(f"http://{host}" for host in hosts)

    def app(environ, start_response):
        try:
            code, kind, body = _respond(environ, backend, hosts, origins)
        except _Refused as refused:
            code, kind, body = _json({"error": str(refused)}, refused.code)
        except ChatError as error:
            code, kind, body = _json({"error": str(error), "can_search": error.can_search},
                                     error.status)
        except AskError as error:
            code, kind, body = _json({"error": redact_secrets(str(error))}, 503)
        except Exception as error:  # details stay off the page; they could quote the question
            print(f"Unexpected error: {type(error).__name__}", file=sys.stderr)
            code, kind, body = _json({"error": "Something went wrong on the server."}, 500)
        start_response(f"{code} {REASONS[code]}", [
            ("Content-Type", kind), ("Content-Length", str(len(body))), *HEADERS])
        return [body]

    return app


def require_login(app, user: str, password: str):
    """Asks for one shared reviewer login before any page or API call.

    Used where no proxy checks the login, such as on Cloud Run. ``/health`` stays
    open, because it says nothing about the server.

    Args:
        app: The application from ``make_app``.
        user: The reviewer user name.
        password: The reviewer password.

    Returns:
        A WSGI application that answers ``401`` without the right login.

    Raises:
        ValueError: If the user or password is empty, or the password is short.
    """
    if not user or len(password) < 12:
        raise ValueError("The reviewer login needs a user name and a password of at least 12 characters.")
    expected = f"{user}:{password}".encode("utf-8")

    def protected(environ, start_response):
        if environ.get("PATH_INFO") == "/health" or _has_login(environ, expected):
            return app(environ, start_response)
        body = b"Please sign in with the reviewer login you were given."
        start_response("401 Unauthorized", [
            ("Content-Type", "text/plain; charset=utf-8"), ("Content-Length", str(len(body))),
            ("WWW-Authenticate", 'Basic realm="Insurance Bot demo", charset="UTF-8"'), *HEADERS])
        return [body]

    return protected


def _has_login(environ, expected: bytes) -> bool:
    scheme, _, value = environ.get("HTTP_AUTHORIZATION", "").partition(" ")
    if scheme.lower() != "basic":
        return False
    try:
        given = base64.b64decode(value.strip(), validate=True)
    except (binascii.Error, ValueError):
        return False
    return hmac.compare_digest(given, expected)  # takes as long for every wrong guess


def _json(data, code: int = 200) -> tuple[int, str, bytes]:
    return code, "application/json", json.dumps(data, ensure_ascii=False).encode("utf-8")


def _respond(environ, backend: Backend, hosts: frozenset[str],
             origins: frozenset[str]) -> tuple[int, str, bytes]:
    method, path = environ["REQUEST_METHOD"], environ.get("PATH_INFO", "/")
    if path == "/health" and method == "GET":  # for Docker; says nothing about the server
        return 200, "text/plain; charset=utf-8", b"ok"
    # Another website open in the same browser must not be able to use this server,
    # for example to spend API credit.
    host, origin = environ.get("HTTP_HOST", ""), environ.get("HTTP_ORIGIN")
    if host not in hosts or (origin and origin not in origins):
        raise _Refused(403, "Open the page at its usual address.")
    if path == "/api/chat":
        if method != "POST":
            raise _Refused(405, "Use POST.")
        return _json(handle(_read_message(environ), backend))
    if method != "GET":
        raise _Refused(405, "Use GET.")
    if path in FILES:
        name, kind = FILES[path]
        return 200, kind, (STATIC / name).read_bytes()
    if path == "/api/status":
        return _json(status(backend))
    if path == "/api/ready":  # answers once the search model is loaded
        backend.warm_up()
        return _json({"ready": True})
    if path == "/api/examples":
        return _json(saved_examples())
    raise _Refused(404, "Not found.")


def _read_message(environ) -> ChatMessage:
    if environ.get("CONTENT_TYPE", "").split(";")[0].strip() != "application/json":
        raise _Refused(415, "Send JSON.")
    try:
        length = int(environ.get("CONTENT_LENGTH") or 0)
    except ValueError:
        length = -1
    if length < 0:
        raise _Refused(400, "Invalid length.")
    if length > MAX_BODY_BYTES:
        raise _Refused(413, "The message is too long.")
    try:
        return ChatMessage.model_validate_json(environ["wsgi.input"].read(length))
    except ValidationError as error:
        fields = {str(problem["loc"][0]) for problem in error.errors() if problem["loc"]}
        if "message" in fields:
            raise _Refused(400, "Please write between 1 and 500 characters.") from None
        raise _Refused(400, "The message has the wrong format.") from None
