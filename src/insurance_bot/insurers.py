"""Per-insurer crawl and extraction configuration.

Each insurer gets one entry here, so crawl code stays the same and only
this file changes when we add the other two insurers.
"""

from dataclasses import dataclass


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
    """

    insurer_id: str
    robots_url: str
    allowed_hosts: frozenset[str]
    content_xpaths: tuple[str, ...] = ("//main", "//article", "//body")
    drop_xpaths: tuple[str, ...] = ()
    title_suffixes: tuple[str, ...] = ()


INSURERS: dict[str, InsurerConfig] = {
    "tk": InsurerConfig(
        insurer_id="tk",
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
