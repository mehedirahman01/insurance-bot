"""Minimal Scrapy spider that fetches one public TK page.

It saves the page's raw HTML to disk and yields one JSON-ready record
describing what was fetched.

Run it from the project root (the folder that contains ``src/`` and ``data/``):

    scrapy runspider src/insurance_bot/crawl/tk_page_spider.py \
        -a url="https://www.tk.de/..." -O data/records.jsonl
"""

from collections.abc import Iterator

import scrapy
from scrapy.http import Response

from insurance_bot.crawl.sitemaps import is_in_scope
from insurance_bot.crawl.storage import save_html_response
from insurance_bot.insurers import get_insurer

INSURER = get_insurer("tk")


class TkPageSpider(scrapy.Spider):
    """Fetches the single TK page given with ``-a url=...``."""

    name = "tk_page"
    allowed_domains = sorted(INSURER.allowed_hosts)
    custom_settings = {
        "ROBOTSTXT_OBEY": True,  # check https://www.tk.de/robots.txt first
        "DOWNLOAD_DELAY": 2.0,  # be polite: wait between requests
        "USER_AGENT": "insurance-bot-learning-project (portfolio crawler)",
    }

    def __init__(self, url: str | None = None, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if not url:
            raise ValueError('Give the page URL: -a url="https://www.tk.de/..."')
        if not is_in_scope(url, INSURER.allowed_hosts):
            allowed = ", ".join(sorted(INSURER.allowed_hosts))
            raise ValueError(f"URL is outside TK's scope ({allowed}): {url}")
        self.start_urls = [url]

    def parse(self, response: Response) -> Iterator[dict]:
        """Saves the raw HTML and yields one record (the callback).

        Off-site redirects never reach this method: Scrapy's offsite filter
        drops them (visible with ``-L INFO``). Use the fetch spider for a
        report of skipped redirects.

        Args:
            response: The page response.

        Yields:
            The metadata record from ``save_html_response``.
        """
        record = save_html_response(response, INSURER.insurer_id)
        self.logger.info("Saved %s", record["raw_path"])
        yield record
