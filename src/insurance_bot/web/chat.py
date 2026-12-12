"""Turns one chat message into the JSON the page shows.

Greetings, thanks and "What can you do?" are answered here, for free. Other messages are
answered by Claude if live answers are on (two calls), or with a free list of official
pages (``mode`` ``search``). No HTTP in here, see ``app.py``.
"""

import json
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from itertools import groupby
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field

from insurance_bot.ask.__main__ import CALLS_PER_QUESTION
from insurance_bot.ask.answer import TEXTS, CitedStatement, number_sources
from insurance_bot.ask.conversation import (
    MAX_ANSWER_CHARS,
    MAX_MESSAGE_CHARS,
    MAX_TURNS,
    ChatResult,
    Turn,
)
from insurance_bot.ask.errors import AskError
from insurance_bot.ask.language import browser_language, chat_language
from insurance_bot.ask.small_talk import REPLIES, SmallTalk, find_small_talk
from insurance_bot.index.__main__ import shorten_excerpt
from insurance_bot.insurers import INSURERS
from insurance_bot.llm import CallLimitError

DEMO_MODEL = "claude-haiku-5-5"  # the server's default; the page can't choose a model
MAX_PAGES = 5
EXCERPT_CHARS = 240
EXAMPLES_PATH = Path(__file__).with_name("saved_examples.json")

PAGE_TEXTS = {
    "en": {
        "found": "Closest {insurer} pages. This is a search result, not an answer.",
        "nothing": "No {insurer} page matches this question.",
    },
    "de": {
        "found": "Am besten passende {insurer}-Seiten. Das ist ein Suchergebnis, keine Antwort.",
        "nothing": "Keine {insurer}-Seite passt zu dieser Frage.",
    },
}

ERROR_TEXTS = {
    "en": {
        "off": "Live answers are switched off. You can search TK's pages for free.",
        "budget": "Live answers have reached today's limit. You can still search TK's pages for free.",
        "unavailable": "I can't write an answer right now. You can search TK's pages instead.",
        "unchecked": "I couldn't check my answer against TK's pages, so I'm not showing it. Please "
                     "ask again, or search TK's pages.",
        "database": "TK's pages can't be searched right now. Please try again later.",
    },
    "de": {
        "off": "Live-Antworten sind ausgeschaltet. Sie können kostenlos in den TK-Seiten suchen.",
        "budget": "Das Tageslimit für Live-Antworten ist erreicht. Sie können weiter kostenlos in "
                  "den TK-Seiten suchen.",
        "unavailable": "Ich kann gerade keine Antwort schreiben. Sie können stattdessen in den "
                       "TK-Seiten suchen.",
        "unchecked": "Ich konnte meine Antwort nicht an den TK-Seiten prüfen und zeige sie deshalb "
                     "nicht. Bitte fragen Sie noch einmal oder suchen Sie in den TK-Seiten.",
        "database": "Die TK-Seiten können gerade nicht durchsucht werden. Bitte versuchen Sie es "
                    "später noch einmal.",
    },
}

ACCOUNT_NOTES = {
    "en": "I can't see your {insurer} account or requests, so I can't check this for you. "
          "Here is where you can:",
    "de": "Ich sehe Ihr {insurer}-Konto und Ihre Anträge nicht und kann das daher nicht für Sie "
          "prüfen. Hier können Sie nachsehen:",
}


class ChatError(Exception):
    """A message that can't be answered. The text is safe to show on the page.

    Attributes:
        status: The HTTP status.
        can_search: Whether free source search would still work.
    """

    def __init__(self, text: str, status: int = 503, can_search: bool = True):
        super().__init__(text)
        self.status, self.can_search = status, can_search


class ChatMessage(BaseModel):
    """What the page sends.

    Attributes:
        message: What the member wrote.
        mode: ``"answer"`` (Claude, if switched on) or ``"search"`` (free).
        language: ``"auto"``, or ``"en"`` / ``"de"`` to override detection.
        last_language: The chat's last certain language, or an empty string.
        browser_language: The browser's language setting, such as ``"de-DE"``.
        history: Earlier turns, oldest first, at most ``MAX_TURNS``.
    """

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    message: str = Field(min_length=1, max_length=MAX_MESSAGE_CHARS)
    mode: Literal["answer", "search"] = "answer"
    language: Literal["auto", "en", "de"] = "auto"
    last_language: Literal["", "en", "de"] = ""
    browser_language: str = Field(default="", max_length=35)
    history: list[Turn] = Field(default_factory=list, max_length=MAX_TURNS)


@dataclass(frozen=True)
class Backend:
    """What the chat needs from the rest of the project; tests pass fakes.

    Attributes:
        search: Free source search, from question and language to passages.
        answer: Claude's answer, from message, earlier turns and language. None
            when live answers are off.
        calls_left: How many Claude calls today's limit still allows.
        insurer_id: The insurer.
        warm_up: Loads the search model if it isn't loaded yet; returns when it is.
    """

    search: Callable[[str, str], list[dict]]
    answer: Callable[[str, Sequence[Turn], str], ChatResult] | None = None
    calls_left: Callable[[], int] = lambda: 0
    insurer_id: str = "tk"
    warm_up: Callable[[], None] = lambda: None


def status(backend: Backend) -> dict:
    """Describes the server for the page. Contains no secrets and no model names."""
    live = backend.answer is not None
    left = backend.calls_left() if live else 0
    return {"live": live, "answers_left": left // CALLS_PER_QUESTION,
            "insurer": backend.insurer_id.upper()}


def saved_examples(path: Path = EXAMPLES_PATH) -> list[dict]:
    """Reads earlier answers that the page shows as labelled examples."""
    return json.loads(path.read_text(encoding="utf-8"))


def reply_language(message: ChatMessage, talk: SmallTalk | None) -> tuple[str, str]:
    """Chooses the reply language and what the chat should remember.

    Args:
        message: The message from the page.
        talk: The message's small talk, if it is only that.

    Returns:
        ``(language, last_language)``.
    """
    last = message.last_language or None
    if message.language != "auto":
        return message.language, message.language
    if talk and talk.certain:
        return talk.language, talk.language
    if talk:  # "Hi" is English, unless the chat is already in German
        language = last or talk.language or browser_language(message.browser_language)
        return language, last or ""
    language, certain = chat_language(message.message, last, message.browser_language)
    return language, language if certain else (last or "")


def handle(message: ChatMessage, backend: Backend) -> dict:
    """Handles one chat message.

    Args:
        message: The message from the page.
        backend: Search and, if switched on, Claude.

    Returns:
        JSON-ready data. Its ``type`` is ``"talk"``, ``"sources"`` or ``"answer"``.

    Raises:
        ChatError: If the message can't be answered. Its text is in the reply language.
    """
    talk = find_small_talk(message.message)
    if talk and talk.kind == "ok" and message.history and message.history[-1].answer.endswith("?"):
        talk = None  # "Yes" answers the bot's question
    language, last = reply_language(message, talk)
    common = {"language": language, "last_language": last}
    if talk:
        return {"type": "talk", **common, "text": REPLIES[language][talk.kind]}
    if message.mode == "search":
        try:
            rows = backend.search(message.message, language)
        except AskError as error:
            raise ChatError(_log(error, ERROR_TEXTS[language]["database"]), can_search=False) from error
        return {**page_results(rows, language, backend.insurer_id), **common}
    if backend.answer is None:
        raise ChatError(ERROR_TEXTS[language]["off"], 403)
    try:
        chat = backend.answer(message.message, message.history, language)
    except AskError as error:
        raise _answer_error(error, language) from error
    result = chat.result
    data = answer_data(result.statements, result.unresolved, result.follow_up, language,
                       backend.insurer_id)
    insurer = backend.insurer_id.upper()
    note = ACCOUNT_NOTES[language].format(insurer=insurer) if chat.about_account else ""
    return {**data, **common, "note": note,
            "turn": {"question": chat.question, "answer": turn_text(data)[:MAX_ANSWER_CHARS]},
            "new_topic": chat.new_topic,
            "answers_left": backend.calls_left() // CALLS_PER_QUESTION}


def _answer_error(error: AskError, language: str) -> ChatError:
    """Turns a failed stage into a message for the member. Details go to the server log."""
    texts = ERROR_TEXTS[language]
    if error.stage == AskError.DATABASE or error.stage == AskError.EMBEDDING:
        return ChatError(_log(error, texts["database"]), can_search=False)
    if _caused_by(error, CallLimitError):
        return ChatError(texts["budget"])
    if error.stage == AskError.VALIDATION:
        return ChatError(_log(error, texts["unchecked"]))
    return ChatError(_log(error, texts["unavailable"]))


def _caused_by(error: BaseException, kind: type) -> bool:
    while error is not None:
        if isinstance(error, kind):
            return True
        error = error.__cause__ or error.__context__
    return False


def _log(error: AskError, text: str) -> str:
    """Logs which stage failed, without any text that could quote the member."""
    causes, cause = [], error.__cause__
    while cause is not None:
        code = getattr(cause, "status_code", None)
        causes.append(type(cause).__name__ + (f" {code}" if code else ""))
        cause = cause.__cause__
    print(f"{error.stage} error: {' <- '.join(causes) or 'no cause'}", file=sys.stderr, flush=True)
    return text


def turn_text(data: dict) -> str:
    """The answer as plain text, so the next message can refer to it."""
    parts = [item["text"] for block in data["blocks"] for item in block["items"]]
    parts += [data["message"], data["unresolved"], data["follow_up"]]
    return " ".join(part for part in parts if part)


def is_official(url: str, insurer_id: str) -> bool:
    """Tells whether a URL is an HTTPS page on the insurer's own site."""
    parts = urlsplit(url)
    return parts.scheme == "https" and parts.hostname in INSURERS[insurer_id].allowed_hosts


def page_results(rows: Sequence[dict], language: str, insurer_id: str) -> dict:
    """Groups found passages by page, so each URL is listed once.

    Args:
        rows: Passages, best first.
        language: ``"en"`` or ``"de"``.
        insurer_id: The insurer.

    Returns:
        Up to ``MAX_PAGES`` pages, each with an excerpt of its best passage.
    """
    best: dict[str, dict] = {}
    for row in rows:
        if is_official(row["final_url"], insurer_id):
            best.setdefault(row["final_url"], row)
    results = [{"title": row["title"], "heading": row["heading"], "url": url,
                "excerpt": shorten_excerpt(_plain(row["excerpt"]), EXCERPT_CHARS)}
               for url, row in list(best.items())[:MAX_PAGES]]
    text = PAGE_TEXTS[language]["found" if results else "nothing"]
    return {"type": "sources", "language": language, "results": results,
            "text": text.format(insurer=insurer_id.upper())}


def _plain(text: str) -> str:
    """Turns list lines into running text for a short excerpt."""
    return text.replace("\n- ", "\n• ").removeprefix("- ")


def answer_data(statements: Sequence[CitedStatement], unresolved: str, follow_up: str,
                language: str, insurer_id: str) -> dict:
    """Arranges an answer for the page.

    Args:
        statements: Cited statements.
        unresolved: What the evidence leaves open, or an empty string.
        follow_up: A question to the member, or an empty string.
        language: ``"en"`` or ``"de"``.
        insurer_id: The insurer.

    Returns:
        Blocks of text with source numbers, and each cited page once.
    """
    texts, numbers = TEXTS[language], number_sources(statements)
    blocks = []
    for layout, group in groupby(statements, key=lambda s: s.layout):
        items = [{"text": s.text, "sources": sorted({numbers[p.final_url] for p in s.passages})}
                 for s in group]
        if layout == "prose":  # neighbouring sentences with the same sources are marked once
            for item, following in zip(items, items[1:]):
                if item["sources"] == following["sources"]:
                    item["sources"] = []
        blocks.append({"layout": layout, "items": items})
    titles = {p.final_url: p.title or p.heading for s in statements for p in s.passages}
    insufficient = not statements and not follow_up
    return {
        "type": "answer", "language": language, "blocks": blocks, "follow_up": follow_up,
        "message": texts["insufficient"].format(insurer=insurer_id.upper()) if insufficient else "",
        "unresolved": unresolved, "unresolved_label": "" if insufficient else texts["unresolved"],
        "sources_label": texts["sources"],
        "sources": [{"number": number, "title": titles[url],
                     "url": url if is_official(url, insurer_id) else ""}
                    for url, number in numbers.items()],
    }
