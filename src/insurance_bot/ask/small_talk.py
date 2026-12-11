"""Answers greetings, thanks and "What can you help with?" locally, without a paid call.

A message counts as small talk only if it consists of nothing else. "Hi, does TK pay
for braces?" is a question.
"""

import re
from dataclasses import dataclass

from insurance_bot.ask.language import words_of

# kind -> language -> phrases. "any": both languages use them. "en_weak": English, but Germans
# use them too, so they don't change the language of a chat that is already going.
PHRASES = {
    "help": {
        "en": """help|help me|can you help|can you help me|what can you do|what can you help with
            |what can you help me with|what can i ask|what can i ask you|how can you help
            |how can you help me|who are you|what are you|how does this work|how do you work""",
        "de": """hilfe|was kannst du|was können sie|was kannst du tun|was können sie tun
            |wobei kannst du helfen|wobei können sie helfen|wobei kannst du mir helfen
            |wobei können sie mir helfen|kannst du mir helfen|können sie mir helfen
            |was kann ich fragen|was kann ich dich fragen|was kann ich sie fragen|wer bist du
            |wer sind sie|wie funktioniert das|wie funktioniert der chat""",
    },
    "thanks": {
        "en": """thank you|thanks|thx|many thanks|thank you very much|thank you so much
            |thanks a lot|thanks so much|cheers|that helps|that helped|very helpful|got it""",
        "de": """danke|dankeschön|danke schön|danke sehr|vielen dank|vielen lieben dank
            |herzlichen dank|besten dank|das hilft mir|das hilft|das hat geholfen""",
    },
    "bye": {
        "en": "bye|goodbye|bye bye|see you|have a nice day|that's all|that is all",
        "de": "tschüss|tschüß|auf wiedersehen|schönen tag noch|das war alles|das wäre alles",
    },
    "greeting": {
        "en": "hello|good morning|good afternoon|good evening|how are you",
        "de": """hallo|guten tag|guten morgen|guten abend|moin|moin moin|servus|grüß gott
            |grüß dich|grüezi|wie geht's|wie geht es dir|wie geht es ihnen""",
        "en_weak": "hi|hey|hi hi",
    },
    "ok": {"any": "ok|okay|super|perfect|perfekt|great|good|gut|toll|prima|nice|cool|yes|ja|no|nein"},
}

REPLIES = {
    "en": {
        "greeting": "Hello! What would you like to know about your TK insurance?",
        "help": "I can answer questions about TK coverage, costs, membership and your insurance "
                "card, using TK's public pages. I can't see member accounts or submit requests "
                "for you.",
        "thanks": "You're welcome! Is there anything else you'd like to know?",
        "bye": "Goodbye, and take care!",
        "ok": "All right. What else would you like to know?",
    },
    "de": {
        "greeting": "Hallo! Was möchten Sie über Ihre TK-Versicherung wissen?",
        "help": "Ich beantworte Fragen zu TK-Leistungen, Kosten, Mitgliedschaft und "
                "Gesundheitskarte. Grundlage sind die öffentlichen TK-Seiten. Ich sehe keine "
                "Mitgliedskonten und kann keine Anträge für Sie stellen.",
        "thanks": "Gern geschehen! Möchten Sie noch etwas wissen?",
        "bye": "Auf Wiedersehen und alles Gute!",
        "ok": "Alles klar. Was möchten Sie noch wissen?",
    },
}


@dataclass(frozen=True)
class SmallTalk:
    """A message that needs no search.

    Attributes:
        kind: A key of ``PHRASES``.
        language: ``"en"``, ``"de"``, or None if both languages use these words.
        certain: Whether the words show the language beyond doubt.
    """

    kind: str
    language: str | None
    certain: bool = True


def _words(text: str) -> str:
    return " ".join(words_of(text))


_TABLE = {_words(phrase): (kind, None if language == "any" else language)
          for kind, languages in PHRASES.items() for language, phrases in languages.items()
          for phrase in phrases.split("|")}
_FILLERS = re.compile(r"(?:^| )(?:please|bitte|again|nochmal|(?:tk |insurance )?bot|tk|there)(?=$| )")
_PATTERN = re.compile(r"(?:^| )(" + "|".join(sorted(map(re.escape, _TABLE), key=len, reverse=True))
                      + r")(?=$| )")


def find_small_talk(message: str) -> SmallTalk | None:
    """Recognises a message that is only small talk.

    Args:
        message: The member's message.

    Returns:
        Its kind and language, or None if there is anything else in it.
    """
    text = " ".join(_FILLERS.sub(" ", _words(message)).split())
    found = [_TABLE[match[1]] for match in _PATTERN.finditer(text)]
    if not found or _PATTERN.sub("", text).strip():
        return None
    kind = min((kind for kind, _ in found), key=list(PHRASES).index)
    languages = {language for _, language in found if language}
    certain = languages - {"en_weak"}
    if len(certain) == 1:
        return SmallTalk(kind, certain.pop())
    return SmallTalk(kind, "en", False) if languages == {"en_weak"} else SmallTalk(kind, None, False)
