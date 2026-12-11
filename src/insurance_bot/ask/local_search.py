"""Source search that costs nothing: no Claude call, only the local index.

Without Claude's German rewrite, two things go wrong. English words find nothing
useful in a German word index, and members' everyday words ("braces",
"Zahnspange") are not TK's ("Kieferorthopädie"). So English questions are searched by
meaning only, and a small word list adds a search with the official German terms.
"""

import re

from insurance_bot.ask.pipeline import TOP_K, Searcher
from insurance_bot.ask.queries import drop_names, merge_results
from insurance_bot.insurers import INSURERS

# (what members write, the official German term). Patterns match at the start of a word.
OFFICIAL_TERMS = tuple((re.compile(rf"\b(?:{pattern})", re.IGNORECASE), term) for pattern, term in (
    (r"braces\b|orthodont|zahnspange", "Kieferorthopädische Behandlung"),
    (r"dentures?\b|dental (crown|bridge|implant)|zahnkrone", "Zahnersatz"),
    (r"(dental|teeth|tooth) clean", "Professionelle Zahnreinigung"),
    (r"dentist|dental check", "Zahnarzt Vorsorge"),
    (r"sick pay|sickness benefit", "Krankengeld"),
    (r"sick note|sick leave|certificate of incapacity", "Krankmeldung Arbeitsunfähigkeit"),
    (r"child(ren)?('s)? (is |are |gets? )?(sick|ill)|sick child", "Kinderkrankengeld"),
    (r"co-?pay", "Zuzahlung"),
    (r"prescri|pharmacy|medicine|medication|drugs?\b", "Arzneimittel Rezept Zuzahlung"),
    (r"reimburs|refund|money back|get back", "Kostenerstattung"),
    (r"health insurance card|insurance card|health card", "Gesundheitskarte"),
    (r"family insurance|co-?insur|insure my (wife|husband|spouse|child|partner)", "Familienversicherung"),
    (r"contribution|premium|monthly (fee|payment)", "Beitrag Beitragshöhe"),
    (r"self-?employed|freelanc", "Selbstständige"),
    (r"student", "Studierende"),
    (r"pensioner|retire", "Rente"),
    (r"unemploy|job ?seeker", "Arbeitslosigkeit"),
    (r"mini-?job", "Minijob"),
    (r"cancel|leave tk|switch(ing)? (insur|health)", "Mitgliedschaft Kündigung Krankenkassenwechsel"),
    (r"join tk|become a member|sign up", "Mitglied werden"),
    (r"abroad|foreign countr|overseas", "Ausland"),
    (r"vaccin", "Impfung"),
    (r"travel vaccin|vaccin.*(trip|travel|holiday)", "Reiseimpfung"),
    (r"pregnan", "Schwangerschaft"),
    (r"midwi", "Hebamme"),
    (r"maternity", "Mutterschaftsgeld"),
    (r"birth\b|childbirth", "Geburt"),
    (r"fertility|ivf\b", "Künstliche Befruchtung"),
    (r"glasses\b|contact lens|brille", "Brille Kontaktlinsen"),
    (r"hearing aid", "Hörgerät"),
    (r"physio", "Physiotherapie Heilmittel"),
    (r"psychotherap|therapist", "Psychotherapie"),
    (r"osteopath", "Osteopathie"),
    (r"hospital", "Krankenhaus"),
    (r"rehab|health resort", "Reha Kur"),
    (r"ambulance|travel costs|transport", "Fahrkosten"),
    (r"household help|home help", "Haushaltshilfe"),
    (r"wheelchair|medical aid|walking aid", "Hilfsmittel"),
    (r"screening|check-?up|preventive", "Früherkennung Vorsorge"),
    (r"bonus", "Bonusprogramm"),
    (r"health course|yoga", "Gesundheitskurse"),
    (r"care levels?\b", "Pflegegrad"),
    (r"care allowance", "Pflegegeld"),
    (r"care leave", "Pflegezeit"),
    (r"caregiver|carer\b|care for my", "Pflegende Angehörige"),
    (r"respite", "Verhinderungspflege"),
    (r"nursing home", "Vollstationäre Pflege Pflegeheim"),
    (r"care (advice|advis|counsel)", "Pflegeberatung"),
    (r"second opinion", "Zweitmeinung"),
    (r"electronic (patient|health) (record|file)", "Elektronische Patientenakte"),
))


def official_terms(question: str) -> str:
    """Finds the official German words for a question's topic.

    Args:
        question: The member's question, in English or German.

    Returns:
        German search words, or an empty string if none are known.
    """
    words = " ".join(term for pattern, term in OFFICIAL_TERMS if pattern.search(question)).split()
    return " ".join(dict.fromkeys(words))


def search_sources(question: str, insurer_id: str, language: str, *, by_meaning: Searcher,
                   hybrid: Searcher) -> list[dict]:
    """Finds passages without any paid call.

    Args:
        question: The member's question.
        insurer_id: The only insurer to search.
        language: ``"en"`` or ``"de"``.
        by_meaning: Vector search.
        hybrid: Vector and German word search combined.

    Returns:
        Passages, best first.
    """
    query = drop_names(question, INSURERS[insurer_id].names)
    results = [(hybrid if language == "de" else by_meaning)(query, insurer_id, TOP_K)]
    terms = official_terms(question)
    if terms:  # goes first: with the right German words the search is more reliable
        results.insert(0, hybrid(f"{terms} {query}", insurer_id, TOP_K))
    return merge_results(results, TOP_K)
