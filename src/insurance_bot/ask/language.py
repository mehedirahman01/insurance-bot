"""Detects locally whether a question is English or German.

The detector counts function words ("the", "how" / "der", "wie"). These are
frequent, short and rarely borrowed, so a German term inside an English question
("What is Pflegezeit?") does not change the result. It needs no model, no
download and no API call.

Words that exist in both languages ("in", "an", "so", "will") are left out.
When the evidence is thin or mixed, the result is None and the user chooses.
"""

import re
import unicodedata

LANGUAGES = ("en", "de")
MIN_WORDS = 3
MIN_HITS = 2
MIN_LEAD = 2.0     # the winner needs at least twice the hits of any other language
MIN_SHARE = 0.2    # and must explain at least a fifth of the words

ENGLISH_WORDS = frozenset("""
    a about after any apply are as at be because been before being between both but by can cannot
    cost costs could cover covered covers did do does doesn during each for from get gets had has
    have having he her his how i if into is isn it its long many may me more much my need no not
    of on one or our out pay pays she should some t than that the their them there these they this
    those to under until us we what when where whether which while who whom whose why with without
    would you your
""".split())

GERMAN_WORDS = frozenset("""
    aber als auf aus bei beim bekomme bekommt bezahlt bis braucht brauche da dann darf dass dem
    den der des die dies diese diesem diesen dieser doch du durch ein eine einem einen einer eines
    er es für gibt gilt habe haben hat hoch ich ihm ihr ihre ihrem ihren im ist ja kann kannst kein
    keine keinen können kostet lange man mein meine meinem meinen meiner mich mir mit muss müssen
    nach nicht noch nur ob oder ohne sein seine sich sie sind soll sollte über um und uns unter vom
    von vor wann warum was welche welchem welchen welcher welches wem wen wenn wer werde werden wie
    wieviel wir wird wo wurde zahlt zu zum zur zwischen übernimmt
""".split())

# Function words of other common languages, to recognise unsupported input.
OTHER_WORDS = frozenset("""
    le la les est une pour que quel quelle quels je mon ma comment combien qui avec dans et sont
    el los las por para qué cómo cuánto cuál puedo una y o
    il che quanto quanta sono di della posso mio uma não você
    de het een van voor ik mijn wat hoe kan zijn naar bij niet wie als om te
    och är jag jeg hvad vad hur det czy jak jest się bir için nasıl
""".split()) - ENGLISH_WORDS - GERMAN_WORDS


def words_of(text: str) -> list[str]:
    """Splits text into lower-case words.

    Args:
        text: Any text. Decomposed umlauts (common on macOS) are composed first.

    Returns:
        The words, without digits or punctuation.
    """
    return re.findall(r"[^\W\d_]+", unicodedata.normalize("NFC", text).lower())


def detect_language(question: str) -> str | None:
    """Classifies a question as English or German.

    Args:
        question: The user's original question.

    Returns:
        ``"en"``, ``"de"``, or None when the question is too short, mixed or
        apparently in another language.
    """
    words = words_of(question)
    if len(words) < MIN_WORDS:
        return None
    hits = {
        "en": sum(word in ENGLISH_WORDS for word in words),
        "de": sum(word in GERMAN_WORDS for word in words),
        "other": sum(word in OTHER_WORDS for word in words),
    }
    ranked = sorted(hits, key=hits.get, reverse=True)
    best, runner_up = ranked[0], ranked[1]
    if best == "other" or hits[best] < MIN_HITS or hits[best] < MIN_SHARE * len(words):
        return None
    if hits[best] < MIN_LEAD * hits[runner_up]:
        return None
    return best


def browser_language(tag: str) -> str:
    """Turns a browser's language setting into a supported language.

    Args:
        tag: A language tag, e.g. ``"de-AT"``.

    Returns:
        ``"en"`` or ``"de"``; English for anything else.
    """
    primary = tag.lower().replace("_", "-").split("-")[0]
    return primary if primary in LANGUAGES else "en"


def hint_language(text: str) -> str | None:
    """Guesses the language of a very short text from a single function word.

    Weaker than ``detect_language``, so use it only when nothing better is known.

    Args:
        text: For example ``"Meine Karte?"``.

    Returns:
        ``"en"``, ``"de"`` or None.
    """
    words = words_of(text)
    if any(word in OTHER_WORDS for word in words):
        return None
    found = {language for language, known in (("en", ENGLISH_WORDS), ("de", GERMAN_WORDS))
             if any(word in known for word in words)}
    return found.pop() if len(found) == 1 else None


def chat_language(message: str, last: str | None, browser: str) -> tuple[str, bool]:
    """Chooses the language of a chat reply. Never needs to ask.

    Args:
        message: The member's message.
        last: The last language that was detected for certain in this chat.
        browser: The browser's language setting.

    Returns:
        ``(language, certain)``. Only a certain language is remembered for later messages.
    """
    detected = detect_language(message)
    if detected:
        return detected, True
    if last in LANGUAGES:
        return last, False
    hint = hint_language(message)
    return (hint, True) if hint else (browser_language(browser), False)
