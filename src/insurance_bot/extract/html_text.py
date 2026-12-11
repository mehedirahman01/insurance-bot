"""Pure HTML-to-text extraction.

Turns one saved HTML page into a title and plain text that keeps the
page structure readable:

    # Pflegezeit
    ## Wer sind nahe Angehörige?
    - Großeltern
    - Eltern

Headings become ``#`` lines and list items become ``-`` (or ``1.``) lines,
so later steps can split text by section. Nothing here reads files or
uses the network.
"""

import re
from collections.abc import Iterable
from dataclasses import dataclass

from lxml import etree, html
from w3lib.encoding import html_to_unicode

from insurance_bot.insurers import InsurerConfig

# Removed for every insurer: never part of the article text.
GENERIC_DROP_XPATHS = (
    "//script", "//style", "//noscript", "//template", "//svg", "//iframe",
    "//nav", "//header", "//footer", "//aside", "//form",
    "//button", "//input", "//select", "//textarea",
    "//*[@role='navigation' or @role='banner' or @role='contentinfo' or @role='dialog']",
    "//*[@aria-hidden='true']",
    # Cookie / consent banners, matched by id or class.
    "//*[contains(translate(@id, 'COKIENST', 'cokienst'), 'cookie')"
    " or contains(translate(@id, 'COKIENST', 'cokienst'), 'consent')"
    " or contains(translate(@class, 'COKIENST', 'cokienst'), 'cookie')"
    " or contains(translate(@class, 'COKIENST', 'cokienst'), 'consent')]",
)

HEADING_TAGS = {"h1": 1, "h2": 2, "h3": 3, "h4": 4, "h5": 5, "h6": 6}
LIST_TAGS = {"ul", "ol", "tkds-list", "tkds-textlist"}
LIST_ITEM_TAGS = {"li", "tkds-list-item", "tkds-textlist-item"}
PARAGRAPH_TAGS = {
    "p", "tkds-text", "blockquote", "pre", "dt", "dd", "figcaption", "caption",
}
CONTAINER_TAGS = {
    "div", "section", "article", "main", "body", "table", "thead", "tbody", "tfoot",
    "dl", "figure", "details", "summary",
}
TABLE_ROW_TAGS = {"tr"}
_SPACES = re.compile(r"\s+")
# Soft hyphens and zero-width spaces are invisible but split words for search.
_INVISIBLE = re.compile("[\u00ad\u200b]")


@dataclass(frozen=True)
class ExtractedPage:
    """Title and text of one page.

    Attributes:
        title: Page title, without the site name.
        text: Main content as plain text with ``#`` headings and ``-`` list items.
    """

    title: str
    text: str


def extract_page(
    html_bytes: bytes, insurer: InsurerConfig, content_type: str = ""
) -> ExtractedPage:
    """Extracts the title and main text from one HTML page.

    Args:
        html_bytes: The raw HTML exactly as saved by the crawler.
        insurer: Supplies the content XPaths, extra drop rules and title suffixes.
        content_type: The saved Content-Type header, used to pick the text
            encoding. Without it, the page's own declaration is used.

    Returns:
        The title and text. Both are empty strings when nothing was found.
    """
    if not html_bytes.strip():
        return ExtractedPage(title="", text="")
    root = parse_html(html_bytes, content_type)
    if root is None:
        return ExtractedPage(title="", text="")

    title = clean_title(root.findtext(".//title") or "", insurer.title_suffixes)
    content = find_content(root, insurer.content_xpaths)
    if content is None:
        return ExtractedPage(title=title, text="")

    remove_elements(content, (*GENERIC_DROP_XPATHS, *insurer.drop_xpaths))
    lines = list(element_lines(content))
    text = "\n\n".join(_merge_list_lines(lines)).strip()
    if not title:
        title = _first_heading(lines)
    return ExtractedPage(title=title, text=text)


def parse_html(html_bytes: bytes, content_type: str = "") -> html.HtmlElement | None:
    """Decodes and parses HTML bytes.

    The encoding comes from the Content-Type header, a byte-order mark or
    ``<meta charset>``, otherwise it is detected from the bytes.

    Args:
        html_bytes: Raw page bytes.
        content_type: Content-Type header value, if known.

    Returns:
        The root element, or None if the bytes are not parseable HTML.
    """
    _, text = html_to_unicode(content_type or None, html_bytes)
    parser = html.HTMLParser(encoding="utf-8")
    try:
        return html.fromstring(text.encode("utf-8"), parser=parser)
    except (etree.ParserError, ValueError):
        return None


def clean_title(raw_title: str, suffixes: Iterable[str]) -> str:
    """Normalizes whitespace and strips a trailing site name.

    Args:
        raw_title: Text of the ``<title>`` element.
        suffixes: Site names to remove, e.g. ``(" - Die Techniker",)``.

    Returns:
        The cleaned title.
    """
    title = normalize_space(raw_title)
    for suffix in suffixes:
        if title.endswith(suffix.strip()) and title != suffix.strip():
            title = title[: -len(suffix.strip())].rstrip(" -|–")
            break
    return title


def find_content(root: html.HtmlElement, xpaths: Iterable[str]) -> html.HtmlElement | None:
    """Returns the first element matched by the XPaths, tried in order.

    Args:
        root: The parsed page.
        xpaths: Candidate XPaths, most specific first.

    Returns:
        The content element, or None if no XPath matches.
    """
    for xpath in xpaths:
        found = root.xpath(xpath)
        if found:
            return found[0]
    return None


def remove_elements(content: html.HtmlElement, xpaths: Iterable[str]) -> None:
    """Deletes matching elements inside ``content``, keeping the text after them.

    XPaths starting with ``//`` are applied relative to ``content``.

    Args:
        content: The element to clean (changed in place).
        xpaths: XPaths of elements to remove.
    """
    for xpath in xpaths:
        relative = "." + xpath if xpath.startswith("//") else xpath
        for element in content.xpath(relative):
            if element is not content and element.getparent() is not None:
                element.drop_tree()  # keeps the element's tail text


def element_lines(element: html.HtmlElement, list_depth: int = 0) -> Iterable[str]:
    """Walks an element and yields one text block per heading, paragraph or list item.

    Args:
        element: The element to walk.
        list_depth: How deeply nested in lists we are (for indentation).

    Yields:
        Text blocks: ``"## Heading"``, ``"- item"``, or a paragraph.
    """
    tag = _tag(element)
    level = heading_level(element)
    if level:
        text = inline_text(element)
        if text:
            yield "#" * level + " " + text
        return
    if tag == "tkds-accordion-item":
        summary = normalize_space(element.get("summary", ""))
        if summary:
            yield "#" * _int(element.get("summary-headline-level"), 3) + " " + summary
        yield from _children_lines(element, list_depth)
        return
    if tag in LIST_TAGS:
        ordered = tag == "ol" or element.get("list-type") == "ordered"
        number = 0
        for child in element:
            if _tag(child) in LIST_ITEM_TAGS:
                number += 1
                marker = f"{number}." if ordered else "-"
                yield from _list_item_lines(child, marker, list_depth)
            else:
                yield from element_lines(child, list_depth)
        return
    if tag in LIST_ITEM_TAGS:  # an item outside a list
        yield from _list_item_lines(element, "-", list_depth)
        return
    if tag in TABLE_ROW_TAGS:
        cells = [inline_text(cell) for cell in element if _tag(cell) in {"td", "th"}]
        row = " | ".join(c for c in cells if c)
        if row:
            yield row
        return
    if (tag in PARAGRAPH_TAGS or not _is_block(element)) and not _has_block_child(element):
        text = inline_text(element)
        if text:
            yield text
        return
    yield from _children_lines(element, list_depth)


def heading_level(element: html.HtmlElement) -> int:
    """Returns 1-6 for heading elements and 0 for anything else.

    Understands ``<h1>``-``<h6>`` and TK's ``<tkds-headline level="2">``.

    Args:
        element: Any element.

    Returns:
        The heading level, or 0.
    """
    tag = _tag(element)
    if tag in HEADING_TAGS:
        return HEADING_TAGS[tag]
    if tag == "tkds-headline":
        return min(max(_int(element.get("level"), 2), 1), 6)
    if element.get("role") == "heading":
        return min(max(_int(element.get("aria-level"), 2), 1), 6)
    return 0


def inline_text(element: html.HtmlElement) -> str:
    """Returns all text inside an element on one line, with tidy spaces.

    Args:
        element: Any element.

    Returns:
        The text with runs of whitespace collapsed to one space.
    """
    return normalize_space(" ".join(element.itertext()))


def normalize_space(text: str) -> str:
    """Collapses whitespace runs to single spaces and removes invisible characters.

    Args:
        text: Any text.

    Returns:
        The tidied text, with spaces before punctuation removed.
    """
    text = _SPACES.sub(" ", _INVISIBLE.sub("", text)).strip()
    return re.sub(r" ([.,;:!?)])", r"\1", text)


def _children_lines(element: html.HtmlElement, list_depth: int) -> Iterable[str]:
    """Yields blocks for children, gathering loose inline text into paragraphs."""
    buffer = [element.text or ""]
    for child in element:
        if not isinstance(child.tag, str):  # comments, processing instructions
            buffer.append(child.tail or "")
            continue
        if _is_block(child):
            paragraph = normalize_space(" ".join(buffer))
            if paragraph:
                yield paragraph
            yield from element_lines(child, list_depth)
            buffer = [child.tail or ""]
        else:
            buffer.append(" ".join(child.itertext()))
            buffer.append(child.tail or "")
    paragraph = normalize_space(" ".join(buffer))
    if paragraph:
        yield paragraph


def _list_item_lines(item: html.HtmlElement, marker: str, list_depth: int) -> Iterable[str]:
    """Yields one line for a list item, then lines for any nested lists."""
    nested = [child for child in item if _tag(child) in LIST_TAGS]
    parts = [item.text or ""]
    for child in item:
        if child in nested:
            parts.append(child.tail or "")
        else:
            parts.append(" ".join(child.itertext()) if isinstance(child.tag, str) else "")
            parts.append(child.tail or "")
    text = normalize_space(" ".join(parts))
    if text:
        yield "  " * list_depth + f"{marker} {text}"
    for child in nested:
        yield from element_lines(child, list_depth + 1)


def _merge_list_lines(lines: list[str]) -> list[str]:
    """Joins consecutive list lines so a list prints without blank lines between items."""
    merged: list[str] = []
    for line in lines:
        if merged and _is_list_line(line) and _is_list_line(merged[-1].split("\n")[-1]):
            merged[-1] += "\n" + line
        else:
            merged.append(line)
    return merged


def _is_list_line(line: str) -> bool:
    return bool(re.match(r"^\s*(-|\d+\.) ", line))


def _first_heading(lines: list[str]) -> str:
    for line in lines:
        if line.startswith("#"):
            return line.lstrip("#").strip()
    return ""


INLINE_RENDER_TAGS = {"span", "strong", "em", "b", "i", "small", "a"}


def _is_block(element: html.HtmlElement) -> bool:
    tag = _tag(element)
    if tag == "tkds-text" and element.get("tag", "").lower() in INLINE_RENDER_TAGS:
        return _has_block_child(element)  # <tkds-text tag="span"> renders inline
    return (
        bool(heading_level(element))
        or tag in LIST_TAGS | LIST_ITEM_TAGS | PARAGRAPH_TAGS | CONTAINER_TAGS | TABLE_ROW_TAGS
        or tag == "tkds-accordion-item"
        or _has_block_child(element)
    )


def _has_block_child(element: html.HtmlElement) -> bool:
    return any(isinstance(child.tag, str) and _is_block(child) for child in element)


def _tag(element) -> str:
    return element.tag.lower() if isinstance(element.tag, str) else ""


def _int(value: str | None, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default
