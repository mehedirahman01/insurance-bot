"""Offline tests for the TK sitemap spider's callbacks.

We build fake Scrapy responses from fixture bytes, so no network is used.
"""

import pytest
import scrapy
from scrapy.exceptions import CloseSpider
from scrapy.http import TextResponse, XmlResponse

from insurance_bot.crawl.tk_sitemap_spider import TkSitemapSpider, parse_limit


def fake_response(url: str, body: bytes, cls=XmlResponse):
    return cls(url=url, body=body, encoding="utf-8", request=scrapy.Request(url))


def run_callback(callback, response):
    """Collects everything a callback yields, stopping at CloseSpider."""
    results = []
    try:
        for result in callback(response):
            results.append(result)
    except CloseSpider as stop:
        results.append(stop)
    return results


def test_robots_yields_one_request_per_unique_sitemap(robots_txt):
    spider = TkSitemapSpider()
    response = fake_response("https://www.tk.de/robots.txt", robots_txt.encode(), TextResponse)

    requests = run_callback(spider.parse_robots, response)

    assert [r.url for r in requests] == [
        "https://www.tk.de/sitemap-index.xml",
        "https://www.tk.de/sitemap-extra.xml",
    ]


def test_index_follows_children_once_and_skips_off_site(sitemap_index_xml):
    spider = TkSitemapSpider()
    response = fake_response("https://www.tk.de/sitemap-index.xml", sitemap_index_xml)

    first = run_callback(spider.parse_sitemap, response)
    again = run_callback(spider.parse_sitemap, response)

    assert [r.url for r in first] == [
        "https://www.tk.de/sitemap-pages-1.xml",
        "https://www.tk.de/sitemap-pages-2.xml",
    ]
    assert again == []  # already queued, not requested twice


def test_urlset_yields_records_and_never_requests_pages(namespaced_urlset_xml):
    spider = TkSitemapSpider(limit="10")
    response = fake_response("https://www.tk.de/sitemap-pages-1.xml", namespaced_urlset_xml)

    results = run_callback(spider.parse_sitemap, response)

    assert not any(isinstance(r, scrapy.Request) for r in results)
    assert results[0] == {
        "insurer_id": "tk",
        "page_url": "https://www.tk.de/techniker/versicherung/mitglied-werden",
        "sitemap_url": "https://www.tk.de/sitemap-pages-1.xml",
    }
    assert len(results) == 3


def test_duplicates_across_sitemaps_are_counted_once(namespaced_urlset_xml, duplicate_urls_xml):
    spider = TkSitemapSpider(limit="10")
    run_callback(spider.parse_sitemap, fake_response("https://www.tk.de/a.xml", namespaced_urlset_xml))
    run_callback(spider.parse_sitemap, fake_response("https://www.tk.de/b.xml", duplicate_urls_xml))

    assert spider.page_urls == [
        "https://www.tk.de/techniker/versicherung/mitglied-werden",
        "https://www.tk.de/techniker/leistungen/zahnersatz",
        "https://www.tk.de/en/health-insurance",
        "https://www.tk.de/techniker/service/kontakt",
    ]  # the repeat and other-insurer.example are dropped


def test_limit_stops_the_spider(namespaced_urlset_xml):
    spider = TkSitemapSpider(limit="2")
    results = run_callback(
        spider.parse_sitemap, fake_response("https://www.tk.de/a.xml", namespaced_urlset_xml)
    )

    assert len(spider.page_urls) == 2
    assert isinstance(results[-1], CloseSpider)


def test_redirect_out_of_scope_is_ignored(namespaced_urlset_xml):
    spider = TkSitemapSpider()
    response = fake_response("https://evil.example.com/sitemap.xml", namespaced_urlset_xml)

    assert run_callback(spider.parse_sitemap, response) == []
    assert spider.page_urls == []


def test_default_limit_is_five():
    assert TkSitemapSpider().limit == 5


@pytest.mark.parametrize("bad", ["0", "-3", "five", ""])
def test_bad_limit_gives_an_actionable_error(bad):
    with pytest.raises(ValueError, match="-a limit="):
        parse_limit(bad)


def test_responses_after_the_limit_are_ignored(namespaced_urlset_xml, duplicate_urls_xml):
    """Scrapy can deliver in-flight responses after CloseSpider; they must add nothing."""
    spider = TkSitemapSpider(limit="2")
    run_callback(spider.parse_sitemap, fake_response("https://www.tk.de/a.xml", namespaced_urlset_xml))
    late = run_callback(spider.parse_sitemap, fake_response("https://www.tk.de/b.xml", duplicate_urls_xml))

    assert late == []
    assert len(spider.page_urls) == 2


def test_prefix_filters_pages_before_counting_toward_limit(prefix_urlset_xml):
    spider = TkSitemapSpider(limit="3", prefix="/techniker/")
    run_callback(spider.parse_sitemap, fake_response("https://www.tk.de/a.xml", prefix_urlset_xml))

    assert spider.page_urls == [
        "https://www.tk.de/techniker",
        "https://www.tk.de/techniker/versicherung/mitglied-werden",
        "https://www.tk.de/techniker/leistungen/zahnersatz?tab=2",
    ]  # /karriere and /techniker-magazin did not use up the limit


def test_prefix_does_not_filter_sitemap_traversal(sitemap_index_xml):
    spider = TkSitemapSpider(prefix="/techniker")
    requests = run_callback(
        spider.parse_sitemap, fake_response("https://www.tk.de/sitemap-index.xml", sitemap_index_xml)
    )

    assert [r.url for r in requests] == [
        "https://www.tk.de/sitemap-pages-1.xml",
        "https://www.tk.de/sitemap-pages-2.xml",
    ]  # sitemap paths don't start with /techniker, but are still followed
