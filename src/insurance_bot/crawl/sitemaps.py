"""Pure helpers for reading robots.txt and sitemap XML.

Nothing here touches the network or the disk, so every function can be
tested with plain strings and bytes.
"""

import gzip
import io
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from typing import Literal
from urllib.parse import urlsplit

from lxml import etree

GZIP_MAGIC = b"\x1f\x8b"
MAX_SITEMAP_BYTES = 50 * 1024 * 1024  # sitemaps.org limit for one file

SitemapKind = Literal["index", "urlset", "unknown"]


@dataclass(frozen=True)
class ParsedSitemap:
    """What one sitemap document contains.

    Attributes:
        kind: ``"index"`` for a sitemap index (lists other sitemaps),
            ``"urlset"`` for a URL sitemap (lists pages), or ``"unknown"``.
        locs: The ``<loc>`` URLs in document order, without duplicates.
    """

    kind: SitemapKind
    locs: tuple[str, ...]


def sitemap_urls_from_robots(robots_text: str) -> list[str]:
    """Extracts ``Sitemap:`` entries from robots.txt text.

    The field name is case-insensitive and comments after ``#`` are ignored.

    Args:
        robots_text: The full robots.txt file as text.

    Returns:
        Unique sitemap URLs in the order they appear.
    """
    found = []
    for line in robots_text.splitlines():
        line = line.split("#", 1)[0].strip()
        field, sep, value = line.partition(":")
        if sep and field.strip().lower() == "sitemap" and value.strip():
            found.append(value.strip())
    return unique(found)


def unique(urls: Iterable[str]) -> list[str]:
    """Removes duplicates while keeping the first-seen order.

    Args:
        urls: URLs, possibly repeated.

    Returns:
        Each URL once, in first-seen order.
    """
    return list(dict.fromkeys(urls))


def is_in_scope(url: str, allowed_hosts: Iterable[str]) -> bool:
    """Checks that a URL is http(s) and its hostname is allowed.

    Args:
        url: Any URL.
        allowed_hosts: Exact hostnames that are in scope, e.g. ``{"www.tk.de"}``.

    Returns:
        True if the scheme is http or https and the hostname is listed.
    """
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    return parts.scheme in {"http", "https"} and host in {h.lower() for h in allowed_hosts}


def maybe_gunzip(body: bytes, max_bytes: int = MAX_SITEMAP_BYTES) -> bytes:
    """Decompresses ``.xml.gz`` sitemaps, leaving plain XML unchanged.

    Args:
        body: Raw response bytes.
        max_bytes: Refuse to decompress more than this many bytes.

    Returns:
        The XML bytes.

    Raises:
        ValueError: If the decompressed file is larger than ``max_bytes``.
    """
    if not body.startswith(GZIP_MAGIC):
        return body
    with gzip.GzipFile(fileobj=io.BytesIO(body)) as gz:
        data = gz.read(max_bytes + 1)
    if len(data) > max_bytes:
        raise ValueError(f"Sitemap is larger than {max_bytes} bytes after decompression")
    return data


def parse_sitemap(xml_bytes: bytes) -> ParsedSitemap:
    """Reads a sitemap index or URL sitemap.

    Works with or without the sitemaps.org XML namespace by comparing
    local tag names (``urlset`` instead of ``{http://...}urlset``).

    Args:
        xml_bytes: The sitemap XML (already decompressed).

    Returns:
        The sitemap kind and its unique ``<loc>`` URLs. Unreadable XML
        gives kind ``"unknown"`` and no URLs.
    """
    parser = etree.XMLParser(
        resolve_entities=False, no_network=True, recover=True, remove_comments=True
    )
    try:
        root = etree.fromstring(xml_bytes, parser=parser)
    except etree.XMLSyntaxError:
        return ParsedSitemap(kind="unknown", locs=())
    if root is None:
        return ParsedSitemap(kind="unknown", locs=())

    root_name = _local_name(root)
    if root_name == "sitemapindex":
        kind, entry_name = "index", "sitemap"
    elif root_name == "urlset":
        kind, entry_name = "urlset", "url"
    else:
        return ParsedSitemap(kind="unknown", locs=())

    return ParsedSitemap(kind=kind, locs=tuple(unique(_entry_locs(root, entry_name))))


def _entry_locs(root: etree._Element, entry_name: str) -> Iterator[str]:
    """Yields the text of each ``<entry_name><loc>`` child."""
    for entry in root:
        if not isinstance(entry.tag, str) or _local_name(entry) != entry_name:
            continue
        for child in entry:
            if isinstance(child.tag, str) and _local_name(child) == "loc":
                text = (child.text or "").strip()
                if text:
                    yield text
                break


def _local_name(element: etree._Element) -> str:
    """Returns a tag name without its namespace."""
    return etree.QName(element).localname


def normalize_path_prefix(prefix: str | None) -> str | None:
    """Cleans up a path prefix given on the command line.

    Adds a leading slash and drops trailing slashes, so ``"karriere/"``
    becomes ``"/karriere"``. An empty value or ``"/"`` means no filter.

    Args:
        prefix: Raw prefix, e.g. ``"/techniker/versicherung"``, or None.

    Returns:
        The normalized prefix, or None when there is nothing to filter.

    Raises:
        ValueError: If the prefix looks like a full URL instead of a path.
    """
    if prefix is None:
        return None
    prefix = prefix.strip()
    if "://" in prefix:
        raise ValueError(
            f"prefix must be a path like /techniker, not a full URL: {prefix!r}"
        )
    prefix = "/" + prefix.strip("/")
    return None if prefix == "/" else prefix


def matches_path_prefix(url: str, prefix: str | None) -> bool:
    """Checks whether a URL's path is the prefix or lies below it.

    Matching respects path boundaries: ``/example`` matches ``/example``
    and ``/example/foo`` but not ``/example-other``. Query strings and
    fragments are ignored. Matching is case-sensitive, like URL paths.

    Args:
        url: A page URL.
        prefix: A prefix from ``normalize_path_prefix``, or None for no filter.

    Returns:
        True if there is no prefix or the path is inside it.
    """
    if prefix is None:
        return True
    path = urlsplit(url).path or "/"
    return path == prefix or path.startswith(prefix + "/")
