"""Tests for the pure robots.txt and sitemap helpers."""

import gzip

import pytest

from insurance_bot.crawl.sitemaps import (
    is_in_scope,
    matches_path_prefix,
    maybe_gunzip,
    normalize_path_prefix,
    parse_sitemap,
    sitemap_urls_from_robots,
)

TK_HOSTS = {"www.tk.de", "tk.de"}


def test_robots_sitemaps_are_found_case_insensitively_and_deduplicated(robots_txt):
    assert sitemap_urls_from_robots(robots_txt) == [
        "https://www.tk.de/sitemap-index.xml",
        "https://www.tk.de/sitemap-extra.xml",
    ]


def test_sitemap_index_lists_unique_child_sitemaps(sitemap_index_xml):
    parsed = parse_sitemap(sitemap_index_xml)

    assert parsed.kind == "index"
    assert parsed.locs == (
        "https://www.tk.de/sitemap-pages-1.xml",
        "https://www.tk.de/sitemap-pages-2.xml",
        "https://evil.example.com/sitemap.xml",
    )


def test_namespaced_urlset_returns_page_locs_only(namespaced_urlset_xml):
    parsed = parse_sitemap(namespaced_urlset_xml)

    assert parsed.kind == "urlset"
    assert parsed.locs == (
        "https://www.tk.de/techniker/versicherung/mitglied-werden",
        "https://www.tk.de/techniker/leistungen/zahnersatz",
        "https://www.tk.de/en/health-insurance",
    )  # the image:loc is not a page URL


def test_duplicate_urls_appear_once(duplicate_urls_xml):
    parsed = parse_sitemap(duplicate_urls_xml)

    assert parsed.kind == "urlset"
    assert parsed.locs.count("https://www.tk.de/techniker/versicherung/mitglied-werden") == 1
    assert len(parsed.locs) == 3


def test_gzipped_sitemap_is_decompressed(namespaced_urlset_xml):
    assert maybe_gunzip(gzip.compress(namespaced_urlset_xml)) == namespaced_urlset_xml
    assert maybe_gunzip(namespaced_urlset_xml) == namespaced_urlset_xml


def test_oversized_gzip_is_refused():
    with pytest.raises(ValueError, match="larger than"):
        maybe_gunzip(gzip.compress(b"x" * 100), max_bytes=10)


@pytest.mark.parametrize("body", [b"", b"not xml", b"<html><body>Hi</body></html>"])
def test_non_sitemaps_are_unknown(body):
    assert parse_sitemap(body).kind == "unknown"
    assert parse_sitemap(body).locs == ()


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://www.tk.de/techniker", True),
        ("https://WWW.TK.DE/techniker", True),
        ("https://tk.de/", True),
        ("https://www.tk.de.evil.com/", False),
        ("https://shop.tk.de/", False),
        ("ftp://www.tk.de/file", False),
        ("/relative/path", False),
    ],
)
def test_scope_checks_exact_hostnames(url, expected):
    assert is_in_scope(url, TK_HOSTS) is expected


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (None, None),
        ("", None),
        ("/", None),
        ("/example", "/example"),
        ("example/", "/example"),
        (" /techniker/versicherung/ ", "/techniker/versicherung"),
    ],
)
def test_prefix_is_normalized(raw, expected):
    assert normalize_path_prefix(raw) == expected


def test_full_url_prefix_gives_an_actionable_error():
    with pytest.raises(ValueError, match="path like /techniker"):
        normalize_path_prefix("https://www.tk.de/techniker")


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://www.tk.de/example", True),
        ("https://www.tk.de/example/", True),
        ("https://www.tk.de/example/foo", True),
        ("https://www.tk.de/example?x=1", True),
        ("https://www.tk.de/example-other", False),
        ("https://www.tk.de/examples/foo", False),
        ("https://www.tk.de/other/example", False),
        ("https://www.tk.de/Example", False),
    ],
)
def test_prefix_respects_path_boundaries(url, expected):
    assert matches_path_prefix(url, "/example") is expected


def test_no_prefix_matches_everything():
    assert matches_path_prefix("https://www.tk.de/anything", None)
