"""Pure rules that decide which discovered URLs are worth crawling.

The rules themselves live in ``insurers.py``. Nothing here touches the network
or the disk.
"""

import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from insurance_bot.crawl.sitemaps import is_in_scope
from insurance_bot.insurers import InsurerConfig, PathRule

NOT_SELECTED = "outside the selected sections"


@dataclass
class Selection:
    """Discovered URLs sorted into pages to crawl and pages to leave out.

    Attributes:
        selected: URL to section name, in crawl order.
        skipped: URL to the reason it is left out.
    """

    selected: dict[str, str] = field(default_factory=dict)
    skipped: dict[str, str] = field(default_factory=dict)


def matching_rule(path: str, rules: Iterable[PathRule]) -> str | None:
    """Finds the first rule that covers a URL path.

    Args:
        path: URL path, e.g. ``"/techniker/pflegeversicherung_2000856"``.
        rules: Rules in order of priority.

    Returns:
        The rule's name, or None if none matches.
    """
    for rule in rules:
        for pattern in rule.patterns:
            # A pattern ending in "/" covers only what lies below it.
            end = "" if pattern.endswith("/") else r"(?=[/_-]|$)"
            if re.match(pattern + end, path):
                return rule.name
    return None


def select_urls(urls: Iterable[str], insurer: InsurerConfig) -> Selection:
    """Sorts discovered URLs by the insurer's crawl rules.

    Query strings and fragments are dropped before deduplicating, because the
    same page is sometimes linked with tracking parameters.

    Args:
        urls: Discovered page URLs, possibly repeated.
        insurer: The insurer's configuration.

    Returns:
        Selected URLs (grouped by section, in the configured order) and skipped URLs.
    """
    selection = Selection()
    found: dict[str, str] = {}
    for url in urls:
        parts = urlsplit(url)
        url = parts._replace(query="", fragment="").geturl()
        if not is_in_scope(url, insurer.allowed_hosts):
            selection.skipped[url] = "other website"
            continue
        reason = matching_rule(parts.path, insurer.skip_rules)
        section = None if reason else matching_rule(parts.path, insurer.sections)
        if section:
            found[url] = section
        else:
            selection.skipped[url] = reason or NOT_SELECTED
    order = [rule.name for rule in insurer.sections]
    selection.selected = dict(sorted(found.items(), key=lambda item: order.index(item[1])))
    return selection
