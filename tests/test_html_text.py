"""Tests for offline HTML extraction, using synthetic pages only."""

import pytest

from insurance_bot.extract.html_text import clean_title, extract_page, normalize_space
from insurance_bot.insurers import InsurerConfig, get_insurer

GENERIC = InsurerConfig(
    insurer_id="test", robots_url="https://example.org/robots.txt",
    allowed_hosts=frozenset({"example.org"}), title_suffixes=(" - Die Techniker",),
)

NOISE = ["Cookies", "Alle akzeptieren", "Startseite", "Menü", "tracking", "color",
         "Brille", "Feedback", "Impressum", "Datenschutz"]


def test_generic_page_keeps_headings_and_nested_lists(generic_article_html):
    page = extract_page(generic_article_html, GENERIC)

    assert page.title == "Zahnersatz"
    assert page.text == (
        "# Zahnersatz\n\n"
        "Die TK zahlt einen Festzuschuss für Zahnersatz.\n\n"
        "## Was ist abgedeckt?\n\n"
        "- Kronen\n"
        "- Brücken\n"
        "  1. festsitzend\n"
        "  2. herausnehmbar\n\n"
        "### Bonusheft\n\n"
        "Mit Bonusheft steigt der Zuschuss."
    )


@pytest.mark.parametrize("noise", NOISE)
def test_generic_page_drops_navigation_footer_scripts_and_cookie_banner(generic_article_html, noise):
    assert noise not in extract_page(generic_article_html, GENERIC).text


def test_tk_components_become_headings_lists_and_paragraphs(tk_style_html):
    page = extract_page(tk_style_html, get_insurer("tk"))

    assert page.title == "Musterleistung"
    assert page.text == (
        "# Musterleistung\n\n"
        "Kurzer Einleitungstext.\n\n"
        "## Abschnitt Eins\n\n"
        "Rufen Sie uns unter 040 - 000 an, werktags.\n\n"
        "- Punkt A\n"
        "- Punkt B\n"
        "1. Schritt 1\n"
        "2. Schritt 2\n\n"
        "### Wie lange dauert es?\n\n"
        "Etwa fünf Wochen."
    )


@pytest.mark.parametrize(
    "noise",
    ["Cookie", "Kontakt", "Startseite", "01.01.2026", "function", "Vollständige Antwort",
     "hilfreich", "Fehler beim Senden", "Impressum", "Versicherung Leistungen"],
)
def test_tk_page_drops_page_chrome(tk_style_html, noise):
    assert noise not in extract_page(tk_style_html, get_insurer("tk")).text


@pytest.mark.parametrize(
    "body",
    [b"", b"   ", b"<html><body><nav>Nur Menu</nav><footer>Impressum</footer></body></html>"],
)
def test_pages_without_content_give_empty_text(body):
    assert extract_page(body, GENERIC).text == ""


def test_title_falls_back_to_first_heading():
    page = extract_page(b"<html><body><main><h2>Nur Text</h2><p>Hallo</p></main></body></html>", GENERIC)
    assert page.title == "Nur Text"


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Pflegezeit - Die Techniker", "Pflegezeit"),
        ("  Our cover   and services | TK ", "Our cover and services"),
        ("Die Techniker", "Die Techniker"),
        ("Ohne Suffix", "Ohne Suffix"),
    ],
)
def test_clean_title(raw, expected):
    assert clean_title(raw, (" - Die Techniker", " | TK")) == expected


@pytest.mark.parametrize(
    ("body", "content_type"),
    [
        ("<html><body><main><p>Gebühr für Zähne</p></main></body></html>".encode(), ""),
        ("<html><body><main><p>Gebühr für Zähne</p></main></body></html>".encode("cp1252"),
         "text/html; charset=windows-1252"),
        ('<html><head><meta charset="iso-8859-1"></head><body><main><p>Gebühr für Zähne</p></main></body></html>'
         .encode("iso-8859-1"), ""),
    ],
)
def test_umlauts_survive_common_encodings(body, content_type):
    assert extract_page(body, GENERIC, content_type).text == "Gebühr für Zähne"


def test_soft_hyphens_and_zero_width_spaces_do_not_split_words():
    assert normalize_space("Kran\u00adken\u00adhaus\u200b und  Reha .") == "Krankenhaus und Reha."
