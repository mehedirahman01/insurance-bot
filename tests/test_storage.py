"""Tests for saving HTML and building metadata records."""

from pathlib import Path

import pytest
import scrapy
from scrapy.http import HtmlResponse

from insurance_bot.crawl.storage import (
    build_record,
    is_html,
    page_urls_from_jsonl,
    raw_path_for,
    save_html_response,
)


def test_raw_path_is_stable_and_differs_per_url():
    a = raw_path_for("https://www.tk.de/a", Path("data/raw/tk"))
    assert a == raw_path_for("https://www.tk.de/a", Path("data/raw/tk"))
    assert a != raw_path_for("https://www.tk.de/b", Path("data/raw/tk"))
    assert a.parent == Path("data/raw/tk") and a.suffix == ".html"


def test_record_is_json_ready():
    record = build_record("tk", "https://a", "https://b", 200, "text/html", Path("data/raw/tk/x.html"))
    assert record["raw_path"] == "data/raw/tk/x.html"
    assert set(record) == {
        "insurer_id", "source_url", "final_url", "http_status", "content_type", "raw_path"
    }


@pytest.mark.parametrize(
    ("content_type", "expected"),
    [
        ("text/html;charset=UTF-8", True),
        ("TEXT/HTML", True),
        ("application/xhtml+xml", True),
        ("application/pdf", False),
        ("", False),
    ],
)
def test_is_html(content_type, expected):
    assert is_html(content_type) is expected


def test_save_writes_exact_bytes_and_points_record_at_the_file(tmp_path):
    body = "<html><body>Zahnersatz – Zuschuss</body></html>".encode()
    original = "https://www.tk.de/old"
    request = scrapy.Request("https://www.tk.de/new", meta={"redirect_urls": [original]})
    response = HtmlResponse(
        url="https://www.tk.de/new", body=body, status=200,
        headers={"Content-Type": "text/html; charset=utf-8"}, request=request,
    )

    record = save_html_response(response, "tk", raw_root=tmp_path)

    assert Path(record["raw_path"]).read_bytes() == body
    assert Path(record["raw_path"]).parent == tmp_path / "tk"
    assert record["source_url"] == original
    assert record["final_url"] == "https://www.tk.de/new"
    assert record["content_type"] == "text/html; charset=utf-8"


def test_discovery_lines_give_unique_urls_in_order():
    lines = [
        '{"insurer_id": "tk", "page_url": "https://www.tk.de/a", "sitemap_url": "s"}\n',
        "\n",
        '{"insurer_id": "tk", "page_url": "https://www.tk.de/b", "sitemap_url": "s"}\n',
        '{"insurer_id": "tk", "page_url": "https://www.tk.de/a", "sitemap_url": "s2"}\n',
    ]
    assert page_urls_from_jsonl(lines) == ["https://www.tk.de/a", "https://www.tk.de/b"]


def test_bad_discovery_line_names_the_line():
    with pytest.raises(ValueError, match="Line 2"):
        page_urls_from_jsonl(['{"page_url": "https://www.tk.de/a"}', '{"url": "x"}'])
