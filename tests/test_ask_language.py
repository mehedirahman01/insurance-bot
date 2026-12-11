"""Offline tests for local English/German detection."""

import json
import unicodedata
from pathlib import Path

import pytest

from insurance_bot.ask.language import detect_language

BENCHMARK = Path(__file__).resolve().parents[1] / "benchmarks" / "tk_bilingual_retrieval.json"
CASES = json.loads(BENCHMARK.read_text(encoding="utf-8"))["cases"]


@pytest.mark.parametrize("case", CASES, ids=lambda c: c["id"])
def test_benchmark_questions_are_detected(case):
    assert detect_language(case["question_en"]) == "en"
    assert detect_language(case["question_de"]) == "de"


@pytest.mark.parametrize(("question", "language"), [
    ("What is Verhinderungspflege?", "en"),  # German term in an English question
    ("Übernimmt die TK Kosten für care leave?", "de"),
    (unicodedata.normalize("NFD", "Muss ich für die Pflege zahlen?"), "de"),
])
def test_borrowed_words_and_decomposed_umlauts(question, language):
    assert detect_language(question) == language


@pytest.mark.parametrize("question", [
    "",
    "???",
    "Hi",
    "Pflegekurs Kosten",
    "TK Pflegekurse kostenlos?",  # three words but no function word
    "What does Pflege für Angehörige in der Familie mean?",  # mixed
    "Combien coûte une assurance pour mon enfant?",
    "¿Cuánto cuesta el seguro para mi hijo?",
    "Hoe lang duurt het om een zorgniveau te krijgen?",
])
def test_unclear_questions_are_not_guessed(question):
    assert detect_language(question) is None
