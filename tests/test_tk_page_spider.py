"""Tests for the one-page spider after it moved to the shared storage helpers."""

from pathlib import Path

import pytest
import scrapy
from scrapy.http import HtmlResponse

from insurance_bot.crawl.tk_page_spider import TkPageSpider


def test_requires_a_url():
    with pytest.raises(ValueError, match="-a url="):
        TkPageSpider()


def test_rejects_urls_outside_tk():
    with pytest.raises(ValueError, match="outside TK's scope"):
        TkPageSpider(url="https://example.com/")


def test_parse_saves_html_and_yields_record(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)  # the spider writes to data/raw/tk relative to here
    url = "https://www.tk.de/techniker/versicherung"
    response = HtmlResponse(
        url=url, body=b"<html>TK</html>", headers={"Content-Type": "text/html"},
        request=scrapy.Request(url),
    )

    [record] = TkPageSpider(url=url).parse(response)

    assert record["source_url"] == record["final_url"] == url
    assert Path(record["raw_path"]).read_bytes() == b"<html>TK</html>"
