"""Offline tests for choosing pages to crawl and reporting coverage."""

import json

import pytest

from insurance_bot.crawl.__main__ import main, page_statuses
from insurance_bot.crawl.scope import matching_rule, select_urls
from insurance_bot.insurers import PathRule, get_insurer

TK = "https://www.tk.de"


@pytest.mark.parametrize(("path", "section"), [
    ("/techniker/pflegeversicherung_2000856", "long-term care"),
    ("/techniker/versicherung/tk-leistungen/weitere-leistungen/krankengeld/dauer-2002568", "sick leave and sick pay"),
    ("/techniker/versicherung/tk-leistungen/zaehne/zahnersatz_2000870", "dental"),
    ("/techniker/versicherung/tk-leistungen/weitere-leistungen/hilfsmittel_2000852", "benefits and treatment"),
])
def test_member_pages_get_the_most_specific_section(path, section):
    assert list(select_urls([TK + path], get_insurer("tk")).selected.values()) == [section]


@pytest.mark.parametrize(("url", "reason"), [
    (f"{TK}/presse/themen/pflege-1", "press"),
    (f"{TK}/karriere/jobs", "careers"),
    (f"{TK}/service/form/1/antrag.form", "forms and apps"),
    (f"{TK}/techniker/meine-tk/kinderkrankengeld-2173688", "login area"),
    (f"{TK}/techniker/versicherung/tk-leistungen/weitere-leistungen/igv-vertraege/kiel-1", "regional contracts"),
    (f"{TK}/techniker/krankheit-und-behandlungen/erkrankungen/husten-1", "outside the selected sections"),
    ("https://evil.example.com/techniker/pflegeversicherung", "other website"),
])
def test_unrelated_pages_are_left_out_with_a_reason(url, reason):
    selection = select_urls([url], get_insurer("tk"))
    assert selection.selected == {} and selection.skipped == {url: reason}


def test_urls_are_deduplicated_without_query_and_ordered_by_section():
    dental = f"{TK}/techniker/versicherung/tk-leistungen/zaehne_2000832"
    care = f"{TK}/techniker/pflegeversicherung/pflegegeld-1"
    selection = select_urls([dental, f"{dental}?tracking=1#top", care], get_insurer("tk"))
    assert list(selection.selected) == [care, dental]


def test_rules_match_whole_path_parts():
    rules = (PathRule("a", ("/x/zahn",)), PathRule("below", ("/x/list/",)))
    assert matching_rule("/x/zahn_12", rules) == "a"
    assert matching_rule("/x/zahnersatz", rules) is None
    assert matching_rule("/x/list/1", rules) == "below"
    assert matching_rule("/x/list-9", rules) is None


def test_page_statuses_cover_every_stage():
    selected = {name: "s" for name in
                ("indexed", "extracted", "empty", "skipped", "moved", "failed", "new")}
    records = [{"source_url": n, "final_url": n} for n in ("indexed", "extracted", "empty")]
    problems = [{"url": "skipped", "outcome": "skipped", "reason": "not_html (application/pdf)"},
                {"url": "moved", "outcome": "skipped", "reason": "redirects_to_known_page -> x"},
                {"url": "failed", "outcome": "failed", "reason": "http_404"}]
    assert page_statuses(selected, records, problems, {"indexed", "extracted"}, {"indexed"}) == {
        "indexed": "indexed", "extracted": "not indexed", "empty": "no text extracted",
        "skipped": "skipped: not_html", "moved": "redirects to another page", "failed": "fetch failed: http_404", "new": "pending"}


def test_select_command_writes_a_file_the_fetch_spider_reads(tmp_path, capsys):
    sitemap, out = tmp_path / "sitemap.jsonl", tmp_path / "selected.jsonl"
    urls = [f"{TK}/presse/x-1", f"{TK}/techniker/pflegeversicherung_2000856"]
    sitemap.write_text("".join(json.dumps({"page_url": u}) + "\n" for u in urls))

    assert main(["select", "--sitemap-file", str(sitemap), "--out", str(out)]) == 0
    assert [json.loads(line)["page_url"] for line in out.read_text().splitlines()] == urls[1:]
    assert "Selected: 1" in capsys.readouterr().out


def test_missing_sitemap_file_explains_the_fix(tmp_path, capsys):
    assert main(["select", "--sitemap-file", str(tmp_path / "nope.jsonl")]) == 1
    assert "Run the sitemap spider" in capsys.readouterr().err
