"""Sitemap discovery preview for TK.

Starts at TK's robots.txt, follows its ``Sitemap:`` entries (and any
sitemap indexes they point to), and prints the first page URLs it finds.
It only downloads robots.txt and sitemap files. The pages themselves are
NOT fetched and no HTML is saved.

Run it from the project root:

    scrapy runspider src/insurance_bot/crawl/tk_sitemap_spider.py
    scrapy runspider src/insurance_bot/crawl/tk_sitemap_spider.py -a limit=20
    scrapy runspider src/insurance_bot/crawl/tk_sitemap_spider.py \
        -a prefix=/techniker -O data/discovered.jsonl

``prefix`` only filters which page URLs are kept. All in-scope sitemaps
are still followed, because any sitemap may list pages under the prefix.
"""

from collections.abc import AsyncIterator, Iterator

import scrapy
from scrapy.exceptions import CloseSpider
from scrapy.http import Response

from insurance_bot.crawl.sitemaps import (
    is_in_scope,
    matches_path_prefix,
    maybe_gunzip,
    normalize_path_prefix,
    parse_sitemap,
    sitemap_urls_from_robots,
)
from insurance_bot.insurers import get_insurer

DEFAULT_LIMIT = 5


def parse_limit(value: str | int) -> int:
    """Turns the ``-a limit=...`` argument into a positive integer.

    Args:
        value: The raw argument, e.g. ``"5"``.

    Returns:
        The limit as an int.

    Raises:
        ValueError: If the value is not a whole number of at least 1.
    """
    try:
        limit = int(value)
    except (TypeError, ValueError):
        raise ValueError(f"limit must be a whole number, got {value!r}. Example: -a limit=10") from None
    if limit < 1:
        raise ValueError(f"limit must be at least 1, got {limit}. Example: -a limit=10")
    return limit


class TkSitemapSpider(scrapy.Spider):
    """Discovers TK page URLs from robots.txt and sitemaps, without fetching pages."""

    name = "tk_sitemaps"
    insurer = get_insurer("tk")
    allowed_domains = sorted(insurer.allowed_hosts)  # Scrapy also drops off-site redirects
    custom_settings = {
        "ROBOTSTXT_OBEY": True,
        "DOWNLOAD_DELAY": 2.0,
        "CONCURRENT_REQUESTS_PER_DOMAIN": 1,
        "USER_AGENT": "insurance-bot-learning-project (portfolio crawler)",
        "LOG_LEVEL": "WARNING",  # keep the preview readable; use -L INFO for details
    }

    def __init__(
        self, limit: str | int = DEFAULT_LIMIT, prefix: str | None = None, *args, **kwargs
    ):
        super().__init__(*args, **kwargs)
        self.limit = parse_limit(limit)
        self.prefix = normalize_path_prefix(prefix)
        self.seen_sitemaps: set[str] = set()
        self.page_urls: list[str] = []
        self.seen_pages: set[str] = set()
        self.sitemaps_read = 0

    async def start(self) -> AsyncIterator[scrapy.Request]:
        """Yields the single starting request: the insurer's robots.txt."""
        yield scrapy.Request(self.insurer.robots_url, callback=self.parse_robots)

    def parse_robots(self, response: Response) -> Iterator[scrapy.Request]:
        """Reads robots.txt and requests each in-scope sitemap once.

        Args:
            response: The robots.txt response.

        Yields:
            Requests for sitemap documents.
        """
        if not self._final_url_in_scope(response):
            return
        sitemap_urls = sitemap_urls_from_robots(response.text)
        if not sitemap_urls:
            self.logger.warning("No Sitemap: lines found in %s", response.url)
        yield from self._sitemap_requests(sitemap_urls)

    def parse_sitemap(self, response: Response) -> Iterator[scrapy.Request | dict]:
        """Reads one sitemap: follows child sitemaps or collects page URLs.

        Args:
            response: A sitemap index or URL sitemap response.

        Yields:
            Requests for child sitemaps, or one record per new page URL.

        Raises:
            CloseSpider: Once ``limit`` page URLs have been collected.
        """
        if self._limit_reached() or not self._final_url_in_scope(response):
            return
        self.sitemaps_read += 1
        try:
            sitemap = parse_sitemap(maybe_gunzip(response.body))
        except ValueError as error:
            self.logger.warning("Skipping %s: %s", response.url, error)
            return

        if sitemap.kind == "index":
            yield from self._sitemap_requests(sitemap.locs)
        elif sitemap.kind == "urlset":
            yield from self._collect_pages(sitemap.locs, response.url)
        else:
            self.logger.warning("Not a sitemap index or URL sitemap: %s", response.url)

    def closed(self, reason: str) -> None:
        """Prints the preview when the spider finishes."""
        insurer = self.insurer.insurer_id.upper()
        scope = f" under {self.prefix}" if self.prefix else ""
        print(f"\n{insurer}: {len(self.page_urls)} unique page URLs{scope} (limit {self.limit}), "
              f"read {self.sitemaps_read} sitemap file(s). Pages were not fetched.")
        for number, url in enumerate(self.page_urls, start=1):
            print(f"{number}. {url}")

    def _sitemap_requests(self, urls) -> Iterator[scrapy.Request]:
        """Yields one request per new, in-scope sitemap URL."""
        for url in urls:
            if self._limit_reached():
                return
            if url in self.seen_sitemaps:
                continue
            if not is_in_scope(url, self.insurer.allowed_hosts):
                self.logger.info("Out of scope sitemap skipped: %s", url)
                continue
            self.seen_sitemaps.add(url)
            yield scrapy.Request(url, callback=self.parse_sitemap)

    def _collect_pages(self, urls, sitemap_url: str) -> Iterator[dict]:
        """Records new in-scope page URLs matching the prefix until the limit is reached."""
        for url in urls:
            if url in self.seen_pages or not is_in_scope(url, self.insurer.allowed_hosts):
                continue
            if not matches_path_prefix(url, self.prefix):
                continue  # filtered before counting toward the limit
            self.seen_pages.add(url)
            self.page_urls.append(url)
            yield {
                "insurer_id": self.insurer.insurer_id,
                "page_url": url,
                "sitemap_url": sitemap_url,
            }
            if self._limit_reached():
                raise CloseSpider("limit_reached")

    def _limit_reached(self) -> bool:
        """True once enough page URLs are collected.

        Scrapy may still deliver responses that were already in flight
        after CloseSpider, so callbacks check this first.
        """
        return len(self.page_urls) >= self.limit

    def _final_url_in_scope(self, response: Response) -> bool:
        """Checks the URL after redirects is still in scope."""
        if is_in_scope(response.url, self.insurer.allowed_hosts):
            return True
        self.logger.warning("Redirected out of scope, ignored: %s", response.url)
        return False
