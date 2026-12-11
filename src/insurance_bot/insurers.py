"""Per-insurer crawl and extraction configuration.

Each insurer gets one entry here, so crawl code stays the same and only
this file changes when we add the other two insurers.
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class PathRule:
    """A named group of URL paths.

    Attributes:
        name: Section name (``"dental"``) or skip reason (``"press"``).
        patterns: Regular expressions matched at the start of the URL path.
            Each must be followed by the end of the path or one of ``/ _ -``,
            so ``/a/b`` also covers TK's ``/a/b_2000123`` and ``/a/b-2000123``.
    """

    name: str
    patterns: tuple[str, ...]


@dataclass(frozen=True)
class InsurerConfig:
    """Crawl and extraction settings for one insurer.

    Attributes:
        insurer_id: Short id used in records and file paths, e.g. ``"tk"``.
        robots_url: Full URL of the insurer's robots.txt.
        allowed_hosts: Hostnames the crawler may request, including after
            redirects. Anything else is out of scope.
        content_xpaths: Where the main text lives, tried in order. The first
            XPath that finds an element is used.
        drop_xpaths: Extra parts to remove inside the content (on top of the
            generic navigation, script, form and cookie-banner rules).
        title_suffixes: Site names to strip from the end of ``<title>``.
        names: What people call the insurer, longest first. Removed from search
            queries, because every page is about the insurer anyway.
        skip_headings: Sections whose passages are not indexed, such as boxes
            that only list links.
        support_urls: Pages on how members reach the insurer. Read as evidence when
            a question is about the member's own account.
        sections: Member-facing parts of the site to crawl, in crawl order.
            The first matching section names the page.
        skip_rules: Parts to leave out, checked before ``sections``.
    """

    insurer_id: str
    robots_url: str
    allowed_hosts: frozenset[str]
    content_xpaths: tuple[str, ...] = ("//main", "//article", "//body")
    drop_xpaths: tuple[str, ...] = ()
    title_suffixes: tuple[str, ...] = ()
    names: tuple[str, ...] = ()
    skip_headings: frozenset[str] = frozenset()
    support_urls: tuple[str, ...] = ()
    sections: tuple[PathRule, ...] = ()
    skip_rules: tuple[PathRule, ...] = ()


# TK's member pages, reviewed against its sitemaps and main navigation (2026-12).
_TK = "/techniker"
_TK_BENEFITS = f"{_TK}/versicherung/tk-leistungen"
_TK_CARE_VISITS = f"{_TK}/krankheit-und-behandlungen/praxisbesuch-und-klinikaufenthalt"

TK_SECTIONS = (
    PathRule("long-term care", (f"{_TK}/pflegeversicherung",)),
    PathRule("sick leave and sick pay", (
        f"{_TK_BENEFITS}/weitere-leistungen/krankengeld",
        f"{_TK}/versicherung/krankengeld",
        f"{_TK}/versicherung/beitrag-zusatztarife/tk-tarife/wahltarife-krankengeld",
        f"{_TK_CARE_VISITS}/krankmeldung",
        f"{_TK}/versicherung/krankenkasse-anliegen-online-erledigen/eau",
    )),
    PathRule("copayments and reimbursements", (
        f"{_TK_BENEFITS}/weitere-leistungen/zuzahlung-und-erstattung",
        f"{_TK_CARE_VISITS}/kostenerstattung-waehlen",
        f"{_TK}/versicherung/krankenkasse-anliegen-online-erledigen/kosten-erstattungen-online-einreichen",
    )),
    PathRule("insurance card", (f"{_TK_BENEFITS}/versichertenkarte",)),
    PathRule("dental", (
        f"{_TK_BENEFITS}/zaehne",
        f"{_TK}/gesundheit-foerdern/frueherkennung/zahnvorsorge",
        f"{_TK}/gesundheit-foerdern/praevention-impfungen/zaehne",
    )),
    PathRule("pregnancy, family and children", (
        f"{_TK_BENEFITS}/schwangerschaft-und-familie",
        f"{_TK_BENEFITS}/leistungen-fuer-kinder-und-jugendliche",
        f"{_TK}/gesundheit-foerdern/schwangerschaft-und-geburt/"
        "(exklusive-services|hebammenbetreuung|schwangerenvorsorge)",
    )),
    PathRule("abroad", (f"{_TK_BENEFITS}/ausland",)),
    PathRule("membership and contributions", (
        f"{_TK}/mitglied-werden",
        f"{_TK}/versicherung/beitrag-zusatztarife",
        f"{_TK}/versicherung/gut-versichert-in-jeder-lebenslage",
        f"{_TK}/(gesetzliche|freiwillige)-krankenversicherung",
        f"{_TK}/aktionen/(mitgliedschaft-beenden|kuendigen-mitgliedschaft)",
        f"{_TK}/ruecknahme-kuendigung",
    )),
    PathRule("prevention and bonus", (
        f"{_TK}/gesundheit-foerdern/frueherkennung",
        f"{_TK}/gesundheit-foerdern/praevention-impfungen",
        f"{_TK}/gesundheit-foerdern/tk-gesundheitskurse",
        f"{_TK}/gesundheit-foerdern/digitale-gesundheit/(tk-bonusprogramm|telemedizin|"
        "aerztliche-videosprechstunde)",
    )),
    PathRule("benefits and treatment", (
        _TK_BENEFITS,
        _TK_CARE_VISITS,
        f"{_TK}/krankheit-und-behandlungen/(igel|arzneimittel|spitzenmedizin)",
    )),
    PathRule("online services and contact", (
        f"{_TK}/versicherung/krankenkasse-anliegen-online-erledigen",
        f"{_TK}/versicherung/digitale-angebote",
        f"{_TK}/versicherung/(kontakt|lob-und-kritik)",
    )),
)

TK_SKIP_RULES = (
    PathRule("press", ("/presse",)),
    PathRule("careers", ("/karriere",)),
    PathRule("employers and partners", (
        "/firmenkunden", "/leistungserbringer", "/vertriebspartner", "/lebenswelten")),
    PathRule("forms and apps", ("/service",)),
    PathRule("login area", (f"{_TK}/meine-tk",)),
    PathRule("other languages", ("/(en|ar|pl|es|zh|tr)",)),
    PathRule("company pages", (f"{_TK}/unternehmensseiten", f"{_TK}/(impressum|bildnachweis)")),
    # One page per regional clinic contract: 229 near-identical pages.
    PathRule("regional contracts", (f"{_TK_BENEFITS}/weitere-leistungen/igv-vertraege/",)),
    PathRule("lifestyle articles", (
        f"{_TK}/versicherung/gut-versichert-in-jeder-lebenslage/versichert-rentner/"
        "(silver-society|beziehungen-pflegen|den-uebergang|eine-frage|gut-aufgestellt|positiv-in|"
        "wendepunkt|rente-managen)",
        f"{_TK}/versicherung/digitale-angebote/online-trainer-kurse-bonuspunkte/",
        f"{_TK_CARE_VISITS}/(schonend-waschen|so-geht-richtiges-putzen)",
    )),
)

INSURERS: dict[str, InsurerConfig] = {
    "tk": InsurerConfig(
        insurer_id="tk",
        names=("Techniker Krankenkasse", "Techniker", "TK"),
        robots_url="https://www.tk.de/robots.txt",
        allowed_hosts=frozenset({"www.tk.de", "tk.de"}),
        # Checked against saved TK pages (2026-12): article text sits in
        # <main id="tkde-maincontent"> as tkds-* web components.
        content_xpaths=("//main[@id='tkde-maincontent']", "//main", "//body"),
        drop_xpaths=(
            "//tkds-breadcrumb",
            "//*[contains(@class, 'contact-button')]",
            "//tkds-floating-action-button",
            "//*[contains(@class, 'article-header__data-and-author')]",
            "//*[contains(@class, 'table-of-contents')]",
            "//tkds-accordion-item/tkds-link",  # "Vollständige Antwort" buttons
            "//tkds-image",
            "//tkds-button",
            "//tkds-alert",
            "//tkds-dialog",
        ),
        title_suffixes=(" - Die Techniker", " | TK"),
        skip_headings=frozenset({"Schnellzugriff"}),
        support_urls=(
            f"https://www.tk.de{_TK}/versicherung/krankenkasse-anliegen-online-erledigen/"
            "tk-app_2027886",  # see the progress of a request
            f"https://www.tk.de{_TK}/versicherung/beitrag-zusatztarife/beitraege-beitragssaetze/"
            "haeufige-fragen-zu-den-tk-beitraegen/bankverbindung-tk-2009018",  # telephone number
        ),
        sections=TK_SECTIONS,
        skip_rules=TK_SKIP_RULES,
    ),
}


def get_insurer(insurer_id: str) -> InsurerConfig:
    """Looks up an insurer's configuration.

    Args:
        insurer_id: Short id, e.g. ``"tk"``.

    Returns:
        The matching configuration.

    Raises:
        KeyError: If the id is unknown. The message lists the known ids.
    """
    try:
        return INSURERS[insurer_id]
    except KeyError:
        known = ", ".join(sorted(INSURERS))
        raise KeyError(f"Unknown insurer {insurer_id!r}. Known insurers: {known}") from None
