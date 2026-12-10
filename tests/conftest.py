"""Shared pytest fixtures: small, offline copies of robots.txt and sitemaps."""

import os
import uuid

import pytest

SITEMAP_NS = "http://www.sitemaps.org/schemas/sitemap/0.9"


@pytest.fixture
def robots_txt() -> str:
    """A robots.txt with mixed-case Sitemap lines, a comment and a duplicate."""
    return (
        "User-agent: *\n"
        "Disallow: /intern/\n"
        "Sitemap: https://www.tk.de/sitemap-index.xml\n"
        "sitemap: https://www.tk.de/sitemap-index.xml  # same again\n"
        "SITEMAP: https://www.tk.de/sitemap-extra.xml\n"
    )


@pytest.fixture
def sitemap_index_xml() -> bytes:
    """A namespaced sitemap index with one repeated child and one off-site child."""
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<sitemapindex xmlns="{SITEMAP_NS}">
  <sitemap><loc>https://www.tk.de/sitemap-pages-1.xml</loc></sitemap>
  <sitemap><loc> https://www.tk.de/sitemap-pages-2.xml </loc></sitemap>
  <sitemap><loc>https://www.tk.de/sitemap-pages-1.xml</loc></sitemap>
  <sitemap><loc>https://evil.example.com/sitemap.xml</loc></sitemap>
</sitemapindex>""".encode()


@pytest.fixture
def namespaced_urlset_xml() -> bytes:
    """A URL sitemap using the sitemaps.org namespace plus an extra image namespace."""
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<urlset xmlns="{SITEMAP_NS}"
        xmlns:image="http://www.google.com/schemas/sitemap-image/1.1">
  <url>
    <loc>https://www.tk.de/techniker/versicherung/mitglied-werden</loc>
    <lastmod>2026-11-01</lastmod>
    <image:image><image:loc>https://www.tk.de/img/a.jpg</image:loc></image:image>
  </url>
  <url><loc>https://www.tk.de/techniker/leistungen/zahnersatz</loc></url>
  <url><loc>https://www.tk.de/en/health-insurance</loc></url>
</urlset>""".encode()


@pytest.fixture
def duplicate_urls_xml() -> bytes:
    """A URL sitemap without a namespace that repeats URLs and lists an off-site page."""
    return b"""<?xml version="1.0"?>
<urlset>
  <url><loc>https://www.tk.de/techniker/versicherung/mitglied-werden</loc></url>
  <url><loc>https://www.tk.de/techniker/versicherung/mitglied-werden</loc></url>
  <url><loc>https://www.tk.de/techniker/service/kontakt</loc></url>
  <url><loc>https://other-insurer.example/page</loc></url>
</urlset>"""


@pytest.fixture
def prefix_urlset_xml() -> bytes:
    """A URL sitemap mixing /karriere pages with /techniker pages and look-alikes."""
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<urlset xmlns="{SITEMAP_NS}">
  <url><loc>https://www.tk.de/karriere/jobs</loc></url>
  <url><loc>https://www.tk.de/karriere/ausbildung</loc></url>
  <url><loc>https://www.tk.de/techniker-magazin/artikel</loc></url>
  <url><loc>https://www.tk.de/techniker</loc></url>
  <url><loc>https://www.tk.de/techniker/versicherung/mitglied-werden</loc></url>
  <url><loc>https://www.tk.de/techniker/leistungen/zahnersatz?tab=2</loc></url>
  <url><loc>https://www.tk.de/techniker/service/kontakt</loc></url>
</urlset>""".encode()


@pytest.fixture
def generic_article_html() -> bytes:
    """A plain-HTML page with navigation, a cookie banner, footer and nested lists."""
    return """<!DOCTYPE html>
<html><head><title>Zahnersatz - Die Techniker</title>
<script>var tracking = "do not extract";</script><style>p {color: red}</style></head>
<body>
  <div id="cookie-banner"><p>Wir verwenden Cookies.</p><button>Alle akzeptieren</button></div>
  <header><a href="/">Startseite</a></header>
  <nav><ul><li>Menü A</li><li>Menü B</li></ul></nav>
  <main>
    <h1>Zahnersatz</h1>
    <p>Die TK zahlt einen <strong>Festzuschuss</strong> für Zahnersatz.</p>
    <h2>Was ist abgedeckt?</h2>
    <ul>
      <li>Kronen</li>
      <li>Brücken
        <ol><li>festsitzend</li><li>herausnehmbar</li></ol>
      </li>
    </ul>
    <h3>Bonusheft</h3>
    <p>Mit Bonusheft steigt der Zuschuss.</p>
    <aside>Auch interessant: Brille</aside>
    <form><label>Feedback</label><textarea></textarea></form>
  </main>
  <footer><p>Impressum · Datenschutz</p></footer>
</body></html>""".encode()


@pytest.fixture
def tk_style_html() -> bytes:
    """A synthetic page shaped like TK's tkds-* web components (no real TK text)."""
    return """<!DOCTYPE html>
<html><head><title>Musterleistung - Die Techniker</title></head>
<body class="tk-frontend is-display-consentmanager">
  <tkds-dialog class="consent-manager"><div class="consent-manager__content">Cookie-Einstellungen</div></tkds-dialog>
  <header class="header" id="tkde-header"><nav class="menu">Versicherung Leistungen</nav></header>
  <main id="tkde-maincontent">
    <div class="contact-button"><tkds-floating-action-button>Kontakt</tkds-floating-action-button></div>
    <script>function e(){return 1}</script>
    <tkds-layout-section class="article-header">
      <tkds-breadcrumb><tkds-breadcrumb-item>Startseite</tkds-breadcrumb-item></tkds-breadcrumb>
      <tkds-headline class="article-header__title" level="1">Musterleistung</tkds-headline>
      <tkds-text class="article-header__teasertext">Kurzer Einleitungstext.</tkds-text>
      <tkds-text class="article-header__data-and-author"><time>01.01.2026</time></tkds-text>
    </tkds-layout-section>
    <nav class="table-of-contents"><ol><li>Abschnitt Eins</li></ol></nav>
    <article><tkds-grid>
      <tkds-headline level="2">Abschnitt Eins</tkds-headline>
      <tkds-text>Rufen Sie uns unter <strong><tkds-text tag="span"><tkds-link inline="true">040 - 000</tkds-link></tkds-text></strong> an, <tkds-text tag="span">werktags</tkds-text>.</tkds-text>
      <tkds-textlist list-type="unordered"><tkds-textlist-item>Punkt A</tkds-textlist-item><tkds-textlist-item>Punkt B</tkds-textlist-item></tkds-textlist>
      <tkds-textlist list-type="ordered"><tkds-textlist-item>Schritt 1</tkds-textlist-item><tkds-textlist-item>Schritt 2</tkds-textlist-item></tkds-textlist>
      <tkds-accordion>
        <tkds-accordion-item summary="Wie lange dauert es?" summary-headline-level="3">
          <div><tkds-text>Etwa fünf Wochen.</tkds-text></div>
          <tkds-link size="medium" href="/x">Vollständige Antwort</tkds-link>
        </tkds-accordion-item>
      </tkds-accordion>
    </tkds-grid></article>
    <tkds-layout-section><aside><form class="article-feedback">
      <tkds-headline>War diese Information hilfreich?</tkds-headline>
      <tkds-alert>Fehler beim Senden</tkds-alert>
    </form></aside></tkds-layout-section>
  </main>
  <footer id="tkde-footer"><nav class="footer-links">Impressum</nav></footer>
</body></html>""".encode()


@pytest.fixture
def extracted_document() -> dict:
    """A synthetic extracted document with nested headings, lists and a long section."""
    long_paragraphs = "\n\n".join(
        f"Absatz {n}. " + " ".join(f"Satz {n}.{s} enthält einige Wörter zur Länge." for s in range(1, 9))
        for n in range(1, 6)
    )
    text = (
        "# Musterleistung\n\n"
        "Kurzer Einleitungstext.\n\n"
        "## Wer hat Anspruch?\n\n"
        "Anspruch haben folgende Personen:\n\n"
        "- Versicherte\n- Familienversicherte\n  1. Kinder\n  2. Ehepartner\n\n"
        "Der Antrag ist formlos.\n\n"
        "## Leistungen\n\n"
        "### Zuschuss\n\n"
        "Wir zahlen einen Zuschuss.\n\n"
        "## Sehr lange Erklärung\n\n" + long_paragraphs
    )
    return {
        "insurer_id": "tk",
        "source_url": "https://www.tk.de/techniker/muster",
        "final_url": "https://www.tk.de/techniker/muster-2",
        "raw_path": "data/raw/tk/abc.html",
        "title": "Musterleistung",
        "text": text,
    }


def make_passage(url: str, index: int, text: str, heading: str = "Abschnitt", insurer_id: str = "tk") -> dict:
    """Builds a valid passage record like the chunk command writes."""
    import hashlib

    return {
        "chunk_id": f"{insurer_id}-{hashlib.sha256(url.encode()).hexdigest()[:12]}-{index:03d}",
        "insurer_id": insurer_id,
        "source_url": url,
        "final_url": url,
        "title": "Pflegezeit",
        "heading": heading,
        "heading_path": ["Pflegezeit", heading],
        "chunk_index": index,
        "text": f"## {heading}\n\n{text}",
        "content_hash": hashlib.sha256(text.encode()).hexdigest()[:16],
    }


@pytest.fixture
def passage_factory():
    """Returns make_passage so tests can build passages with chosen values."""
    return make_passage


@pytest.fixture
def conn():
    """A database connection inside a throwaway schema (needs TEST_DATABASE_URL)."""
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("TEST_DATABASE_URL is not set")
    schema = f"test_{uuid.uuid4().hex[:12]}"
    from insurance_bot.index import db

    with db.connect(url) as connection:
        connection.autocommit = True
        try:  # pgvector lives in public so every test schema can use the vector type
            connection.execute("CREATE EXTENSION IF NOT EXISTS vector")
        except Exception:  # plain PostgreSQL without pgvector: vector tests will skip
            pass
        connection.execute(f"CREATE SCHEMA {schema}")
        connection.execute(f"SET search_path TO {schema}, public")
        try:
            db.ensure_schema(connection)
            yield connection
        finally:
            connection.execute(f"DROP SCHEMA {schema} CASCADE")


class HashingEmbedder:
    """Tiny offline stand-in for a real model: hashes words into a fixed-size vector.

    Texts that share words get similar vectors, which is enough to test
    storage, freshness and ranking without downloading anything.
    """

    def __init__(self, model_id: str = "test/hashing-64", dimensions: int = 64):
        self.model_id = model_id
        self.dimensions = dimensions
        self.calls: list[list[str]] = []

    def _vector(self, text: str) -> list[float]:
        import hashlib
        import math
        import re

        vector = [0.0] * self.dimensions
        for word in re.findall(r"\w+", text.lower()):
            if word in {"query", "passage"}:
                continue
            digest = hashlib.sha256(word[:6].encode()).digest()
            vector[digest[0] % self.dimensions] += 1.0
        norm = math.sqrt(sum(v * v for v in vector)) or 1.0
        return [v / norm for v in vector]

    def embed_passages(self, texts):
        self.calls.append(list(texts))
        return [self._vector(t) for t in texts]

    def embed_query(self, text):
        return self._vector(text)


@pytest.fixture
def hashing_embedder():
    """A fresh offline embedder for each test."""
    return HashingEmbedder()
