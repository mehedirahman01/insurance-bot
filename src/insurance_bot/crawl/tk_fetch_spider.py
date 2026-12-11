"""Bounded batch download of TK pages found by sitemap discovery.

Reads the JSONL file written by the sitemap spider, fetches the first
``limit`` page URLs (default 5), saves each HTML page and yields one
metadata record per saved file. Skipped and failed requests are reported
separately at the end.

Run it from the project root:

    scrapy runspider src/insurance_bot/crawl/tk_fetch_spider.py \\
        -a urls_file=data/discovered.jsonl -O data/records.jsonl

For a larger crawl, pass ``records_file`` instead of ``-O``. The spider then
appends to that file, skips URLs that are already in it, and fetches the next
``limit`` URLs each time it is run:

    scrapy runspider src/insurance_bot/crawl/tk_fetch_spider.py \\
        -a urls_file=data/discovered.jsonl -a records_file=data/records.jsonl -a limit=200
"""

from collections import Counter
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from urllib.parse import urljoin

import scrapy
from scrapy.exceptions import IgnoreRequest
from scrapy.http import Response
from scrapy.spidermiddlewares.httperror import HttpError
from twisted.python.failure import Failure

from insurance_bot.crawl.sitemaps import is_in_scope
from insurance_bot.crawl.storage import (
    RAW_ROOT,
    CrawlLog,
    is_html,
    page_urls_from_jsonl,
    requested_url,
    save_html_response,
)
from insurance_bot.crawl.tk_sitemap_spider import DEFAULT_LIMIT, parse_limit
from insurance_bot.insurers import get_insurer


REDIRECT_STATUSES = (301, 302, 303, 307, 308)
MAX_REDIRECTS = 5


def classify_failure(failure: Failure) -> tuple[str, str]:
    """Sorts a failed request into "skipped" (we chose not to fetch) or "failed".

    Args:
        failure: The Twisted failure passed to a Scrapy errback.

    Returns:
        ``(outcome, reason)``, e.g. ``("skipped", "robots_txt")`` or
        ``("failed", "http_404")``.
    """
    if failure.check(HttpError):
        return "failed", f"http_{failure.value.response.status}"
    if failure.check(IgnoreRequest):
        message = str(failure.value).lower()
        if "robots.txt" in message:
            return "skipped", "robots_txt"
        if "offsite" in message:
            return "skipped", "out_of_scope_redirect"
        return "skipped", f"ignored: {failure.value}"
    return "failed", type(failure.value).__name__


def summarize_reasons(outcomes: list[tuple[str, str]]) -> str:
    """Counts outcomes by the first word of their reason.

    Args:
        outcomes: ``(url, reason)`` pairs, e.g. ``("https://...", "http_404")``.

    Returns:
        Text like ``"{'http_404': 2}"``, or ``""`` when there are none.
    """
    counts = Counter(reason.split(" ")[0] for _, reason in outcomes)
    return str(dict(counts)) if counts else ""


class TkFetchSpider(scrapy.Spider):
    """Downloads a small batch of discovered TK pages."""

    name = "tk_fetch"
    insurer = get_insurer("tk")
    allowed_domains = sorted(insurer.allowed_hosts)  # also drops off-site redirects
    custom_settings = {
        "ROBOTSTXT_OBEY": True,
        "DOWNLOAD_DELAY": 2.0,
        "CONCURRENT_REQUESTS_PER_DOMAIN": 1,
        "USER_AGENT": "insurance-bot-learning-project (portfolio crawler)",
        "LOG_LEVEL": "WARNING",  # keep the report readable; use -L INFO for details
    }

    def __init__(
        self,
        urls_file: str | None = None,
        limit: str | int = DEFAULT_LIMIT,
        raw_root: str | Path = RAW_ROOT,
        records_file: str | None = None,
        *args,
        **kwargs,
    ):
        super().__init__(*args, **kwargs)
        if not urls_file:
            raise ValueError(
                "Give the discovery file: -a urls_file=data/discovered.jsonl "
                "(create it with the sitemap spider and -O data/discovered.jsonl)"
            )
        path = Path(urls_file)
        if not path.is_file():
            raise ValueError(f"urls_file not found: {path}. Run the sitemap spider with -O {path} first.")
        self.limit = parse_limit(limit)
        self.raw_root = Path(raw_root)
        with path.open(encoding="utf-8") as lines:
            page_urls = page_urls_from_jsonl(lines)
        self.log = CrawlLog(Path(records_file)) if records_file else None
        finished = self.log.finished_urls() if self.log else set()
        # A redirect to one of these needs no second download.
        self.known_pages = {*page_urls, *(self.log.saved_pages() if self.log else ())}
        pending = [url for url in page_urls if url not in finished]
        self.already_finished = len(page_urls) - len(pending)
        self.page_urls = pending[: self.limit]
        self.left_for_later = len(pending) - len(self.page_urls)
        self.saved: list[dict] = []
        self.skipped: list[tuple[str, str]] = []  # (url, reason)
        self.failed: list[tuple[str, str]] = []  # (url, reason)
        self.requested: list[str] = []

    async def start(self) -> AsyncIterator[scrapy.Request]:
        """Yields one request per in-scope URL from the discovery file."""
        for request in self.page_requests():
            yield request

    def page_requests(self) -> Iterator[scrapy.Request]:
        """Builds the page requests, skipping out-of-scope URLs up front.

        Yields:
            One request per in-scope URL, with ``parse_page`` and ``on_error``.
        """
        for url in self.page_urls:
            if not is_in_scope(url, self.insurer.allowed_hosts):
                self._skip(url, "out_of_scope")
                continue
            self.requested.append(url)
            yield self._page_request(url, redirect_urls=[])

    def _page_request(self, url: str, redirect_urls: list[str]) -> scrapy.Request:
        """Builds a page request that hands redirects to ``parse_page``.

        We follow redirects ourselves (instead of Scrapy's redirect
        middleware) so an off-site redirect is reported, not silently dropped.
        """
        return scrapy.Request(
            url,
            callback=self.parse_page,
            errback=self.on_error,
            meta={
                "dont_redirect": True,
                "handle_httpstatus_list": list(REDIRECT_STATUSES),
                "redirect_urls": redirect_urls,
            },
        )

    def parse_page(self, response: Response) -> Iterator[dict | scrapy.Request]:
        """Follows an in-scope redirect, or saves an HTML page and yields its record.

        Args:
            response: A 2xx page response or a 3xx redirect.

        Yields:
            A request for the redirect target, or one record per saved HTML file.
        """
        if response.status in REDIRECT_STATUSES:
            yield from self._follow_redirect(response)
            return
        if not is_in_scope(response.url, self.insurer.allowed_hosts):
            self._skip(requested_url(response), "out_of_scope_redirect")
            return
        content_type = response.headers.get("Content-Type", b"").decode("latin-1")
        if not is_html(content_type):
            self._skip(requested_url(response), f"not_html ({content_type or 'no Content-Type'})")
            return
        try:
            record = save_html_response(response, self.insurer.insurer_id, self.raw_root)
        except OSError as error:
            self._fail(requested_url(response), f"save_error: {error}")
            return
        self.saved.append(record)
        if self.log:
            self.log.add_saved(record)
        yield record

    def _follow_redirect(self, response: Response) -> Iterator[scrapy.Request]:
        """Checks a redirect's target against the scope before following it."""
        chain = [*response.meta.get("redirect_urls", []), response.url]
        source = chain[0]
        location = response.headers.get("Location", b"").decode("latin-1")
        if not location:
            self._fail(source, f"http_{response.status}_without_location")
        elif len(chain) > MAX_REDIRECTS:
            self._fail(source, "too_many_redirects")
        else:
            target = urljoin(response.url, location)
            if target in self.known_pages:
                self._skip(source, f"redirects_to_known_page -> {target}")
            elif is_in_scope(target, self.insurer.allowed_hosts):
                self.known_pages.add(target)
                yield self._page_request(target, redirect_urls=chain)
            else:
                self._skip(source, f"out_of_scope_redirect -> {target}")

    def on_error(self, failure: Failure) -> None:
        """Records why a request was skipped or failed (the errback)."""
        outcome, reason = classify_failure(failure)
        url = (failure.request.meta.get("redirect_urls") or [failure.request.url])[0]
        (self._skip if outcome == "skipped" else self._fail)(url, reason)

    def _skip(self, url: str, reason: str) -> None:
        """Records a request we chose not to make or keep."""
        self.skipped.append((url, reason))
        if self.log:
            self.log.add_problem(url, "skipped", reason)

    def _fail(self, url: str, reason: str) -> None:
        """Records a request that went wrong; a resumed crawl tries it again."""
        self.failed.append((url, reason))
        if self.log:
            self.log.add_problem(url, "failed", reason)

    def closed(self, reason: str) -> None:
        """Prints a saved / skipped / failed report."""
        accounted = {r["source_url"] for r in self.saved} | {u for u, _ in self.skipped + self.failed}
        for url in self.requested:
            if url not in accounted:  # safety net: Scrapy dropped it without telling us
                self._fail(url, "no_response (run with -L INFO to see why)")
        insurer = self.insurer.insurer_id.upper()
        print(f"\n{insurer} fetch: {len(self.page_urls)} URL(s) requested (limit {self.limit})")
        if self.log:
            print(f"Already finished: {self.already_finished}. Left for the next run: {self.left_for_later}")
        print(f"Saved:   {len(self.saved)}")
        for record in self.saved:
            print(f"  {record['source_url']} -> {record['raw_path']}")
        print(f"Skipped: {len(self.skipped)} {summarize_reasons(self.skipped)}")
        for url, why in self.skipped:
            print(f"  {url} ({why})")
        print(f"Failed:  {len(self.failed)} {summarize_reasons(self.failed)}")
        for url, why in self.failed:
            print(f"  {url} ({why})")
