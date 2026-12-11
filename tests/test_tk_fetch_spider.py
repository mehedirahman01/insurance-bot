"""Offline tests for the discovery-to-download handoff and the fetch spider."""

import json
from pathlib import Path

import pytest
import scrapy
from scrapy.exceptions import IgnoreRequest
from scrapy.http import HtmlResponse, Response, XmlResponse
from scrapy.spidermiddlewares.httperror import HttpError
from twisted.python.failure import Failure

from insurance_bot.crawl.tk_fetch_spider import TkFetchSpider, classify_failure
from insurance_bot.crawl.tk_sitemap_spider import TkSitemapSpider


def discover_to_file(xml: bytes, path: Path, **spider_args) -> list[str]:
    """Runs discovery on a fixture and writes JSONL like ``-O`` would."""
    spider = TkSitemapSpider(**spider_args)
    response = XmlResponse(
        url="https://www.tk.de/sitemap.xml", body=xml,
        request=scrapy.Request("https://www.tk.de/sitemap.xml"),
    )
    items = []
    try:
        for item in spider.parse_sitemap(response):
            items.append(item)
    except Exception:  # CloseSpider at the limit
        pass
    path.write_text("".join(json.dumps(i) + "\n" for i in items), encoding="utf-8")
    return [i["page_url"] for i in items]


def html_response(url: str, body: bytes = b"<html>ok</html>", content_type="text/html", meta=None):
    request = scrapy.Request(url, meta=meta or {})
    return HtmlResponse(url=url, body=body, headers={"Content-Type": content_type}, request=request)


@pytest.fixture
def discovered_file(tmp_path, prefix_urlset_xml):
    path = tmp_path / "discovered.jsonl"
    urls = discover_to_file(prefix_urlset_xml, path, prefix="/techniker", limit="10")
    return path, urls


def test_fetch_requests_exactly_the_discovered_urls(discovered_file, tmp_path):
    path, discovered = discovered_file
    spider = TkFetchSpider(urls_file=str(path), limit="10", raw_root=tmp_path / "raw")

    assert [r.url for r in spider.page_requests()] == discovered
    assert all("/karriere" not in url for url in discovered)


def test_fetch_defaults_to_five_pages(tmp_path):
    path = tmp_path / "d.jsonl"
    path.write_text("".join(
        json.dumps({"page_url": f"https://www.tk.de/techniker/p{i}"}) + "\n" for i in range(8)
    ))
    spider = TkFetchSpider(urls_file=str(path), raw_root=tmp_path / "raw")

    assert len(list(spider.page_requests())) == 5


def test_out_of_scope_urls_are_skipped_not_requested(tmp_path):
    path = tmp_path / "d.jsonl"
    path.write_text(
        json.dumps({"page_url": "https://evil.example.com/x"}) + "\n"
        + json.dumps({"page_url": "https://www.tk.de/techniker"}) + "\n"
    )
    spider = TkFetchSpider(urls_file=str(path), raw_root=tmp_path / "raw")

    assert [r.url for r in spider.page_requests()] == ["https://www.tk.de/techniker"]
    assert spider.skipped == [("https://evil.example.com/x", "out_of_scope")]


def test_saved_page_has_one_record_pointing_at_the_file(discovered_file, tmp_path):
    path, discovered = discovered_file
    spider = TkFetchSpider(urls_file=str(path), raw_root=tmp_path / "raw")
    body = b"<html><h1>Mitglied werden</h1></html>"

    records = list(spider.parse_page(html_response(discovered[0], body, "text/html; charset=UTF-8")))

    assert len(records) == 1
    assert records[0]["source_url"] == discovered[0]
    assert Path(records[0]["raw_path"]).read_bytes() == body
    assert spider.saved == records


def test_non_html_is_skipped_and_not_saved(tmp_path, discovered_file):
    path, _ = discovered_file
    spider = TkFetchSpider(urls_file=str(path), raw_root=tmp_path / "raw")

    assert list(spider.parse_page(html_response("https://www.tk.de/doc.pdf", b"%PDF", "application/pdf"))) == []
    assert spider.skipped[0][1].startswith("not_html")
    assert not (tmp_path / "raw").exists()


def _failure(exc, url="https://www.tk.de/techniker/x", meta=None):
    failure = Failure(exc)
    failure.request = scrapy.Request(url, meta=meta or {})
    return failure


@pytest.mark.parametrize(
    ("exc", "expected"),
    [
        (IgnoreRequest("Forbidden by robots.txt"), ("skipped", "robots_txt")),
        (IgnoreRequest("Filtered offsite request to 'evil.example.com'"), ("skipped", "out_of_scope_redirect")),
        (HttpError(Response("https://www.tk.de/x", status=404)), ("failed", "http_404")),
        (TimeoutError("timed out"), ("failed", "TimeoutError")),
    ],
)
def test_failures_are_classified(exc, expected):
    assert classify_failure(_failure(exc)) == expected


def test_errback_reports_the_originally_requested_url(tmp_path, discovered_file):
    path, _ = discovered_file
    spider = TkFetchSpider(urls_file=str(path), raw_root=tmp_path / "raw")
    failure = _failure(
        IgnoreRequest("Filtered offsite request to 'evil.example.com'"),
        url="https://evil.example.com/landing",
        meta={"redirect_urls": ["https://www.tk.de/techniker/moved"]},
    )

    spider.on_error(failure)

    assert spider.skipped == [("https://www.tk.de/techniker/moved", "out_of_scope_redirect")]
    assert spider.failed == []


def test_missing_urls_file_gives_an_actionable_error(tmp_path):
    with pytest.raises(ValueError, match="sitemap spider"):
        TkFetchSpider(urls_file=str(tmp_path / "nope.jsonl"))


def redirect_response(url: str, location: str, chain=None):
    request = scrapy.Request(url, meta={"redirect_urls": chain or []})
    return Response(url=url, status=301, headers={"Location": location}, request=request)


def test_in_scope_redirect_is_followed_and_keeps_the_original_url(tmp_path, discovered_file):
    path, _ = discovered_file
    spider = TkFetchSpider(urls_file=str(path), raw_root=tmp_path / "raw")

    [follow] = spider.parse_page(redirect_response("https://www.tk.de/techniker/old", "/techniker/new"))
    assert follow.url == "https://www.tk.de/techniker/new"
    assert follow.meta["redirect_urls"] == ["https://www.tk.de/techniker/old"]

    final = html_response(follow.url, meta=follow.meta)
    [record] = spider.parse_page(final)
    assert record["source_url"] == "https://www.tk.de/techniker/old"
    assert record["final_url"] == "https://www.tk.de/techniker/new"


def test_out_of_scope_redirect_is_reported_as_skipped(tmp_path, discovered_file):
    path, _ = discovered_file
    spider = TkFetchSpider(urls_file=str(path), raw_root=tmp_path / "raw")

    result = list(spider.parse_page(
        redirect_response("https://www.tk.de/techniker/old", "https://evil.example.com/x")
    ))

    assert result == []
    assert spider.skipped == [
        ("https://www.tk.de/techniker/old", "out_of_scope_redirect -> https://evil.example.com/x")
    ]


def test_redirect_loops_stop(tmp_path, discovered_file):
    path, _ = discovered_file
    spider = TkFetchSpider(urls_file=str(path), raw_root=tmp_path / "raw")
    chain = [f"https://www.tk.de/techniker/r{i}" for i in range(5)]

    assert list(spider.parse_page(redirect_response("https://www.tk.de/techniker/r5", "/techniker/r6", chain))) == []
    assert spider.failed == [("https://www.tk.de/techniker/r0", "too_many_redirects")]


def test_summarize_reasons_counts_by_first_word():
    from insurance_bot.crawl.tk_fetch_spider import summarize_reasons

    outcomes = [("u1", "http_404"), ("u2", "http_404"), ("u3", "out_of_scope_redirect -> https://x")]
    assert summarize_reasons(outcomes) == "{'http_404': 2, 'out_of_scope_redirect': 1}"
    assert summarize_reasons([]) == ""


# Resumable crawls

@pytest.fixture
def resumable(discovered_file, tmp_path):
    """Builds a spider that keeps its progress in tmp_path, as a fresh process would."""
    path, urls = discovered_file

    def make(limit="2"):
        return TkFetchSpider(urls_file=str(path), limit=limit, raw_root=tmp_path / "raw",
                             records_file=str(tmp_path / "records.jsonl"))

    return make, urls


def test_each_run_fetches_the_next_unfinished_pages(resumable):
    make, urls = resumable
    first = make()
    for request in first.page_requests():
        list(first.parse_page(html_response(request.url)))

    second = make()
    assert [r.url for r in second.page_requests()] == urls[2:4]
    assert second.already_finished == 2 and second.left_for_later == len(urls) - 4


def test_failures_are_retried_in_later_runs_but_not_forever(resumable):
    make, urls = resumable
    for _ in range(3):
        spider = make(limit="1")
        assert [r.url for r in spider.page_requests()] == urls[:1]
        spider.on_error(_failure(TimeoutError(), url=urls[0]))

    assert [r.url for r in make(limit="1").page_requests()] == urls[1:2]


def test_skipped_pages_are_not_requested_again(resumable):
    make, urls = resumable
    list(make().parse_page(html_response(urls[0], b"%PDF", "application/pdf")))
    assert urls[0] not in [r.url for r in make(limit="10").page_requests()]


def test_redirect_to_a_listed_or_saved_page_is_not_downloaded_twice(resumable):
    make, urls = resumable
    spider = make()
    [follow] = spider.parse_page(redirect_response("https://www.tk.de/techniker/old", "/techniker/elsewhere"))
    list(spider.parse_page(html_response(follow.url, meta=follow.meta)))

    later = make()
    for target in (urls[1], follow.url):
        assert list(later.parse_page(redirect_response("https://www.tk.de/techniker/faq", target))) == []
    assert [reason.split(" ")[0] for _, reason in later.skipped] == ["redirects_to_known_page"] * 2


def test_a_half_written_record_is_ignored(resumable, tmp_path):
    make, urls = resumable
    (tmp_path / "records.jsonl").write_text('{"source_url": "https://www.tk')
    assert [r.url for r in make().page_requests()] == urls[:2]
