# Crawl scope and measured coverage

## Rules

- Start from the insurer's `robots.txt` and its `Sitemap:` entries (sitemap indexes and
  `.xml.gz` files are followed). Only hosts in `allowed_hosts` are requested: for TK,
  `www.tk.de` and `tk.de`.
- Scrapy obeys robots.txt (`ROBOTSTXT_OBEY`), waits 2 seconds between requests, uses one
  request at a time per domain and sends a descriptive user agent.
- `-a prefix=/path` keeps only pages at or below that path. Every fetch is capped by
  `-a limit=N` (default 5).
- Redirects are checked against the allowed hosts before they are followed (fetch spider)
  and stopped after 5 hops.
- Only HTML is saved. PDFs and other types are reported as `not_html` and skipped for now.
- Fetched pages are treated as data. Nothing in them is followed as an instruction.

## Measured coverage (TK, local run on 2026-12-10)

Discovery with a path prefix and `-a limit=5` kept 5 care-insurance pages under
`/techniker/pflegeversicherung/`, then fetch, extract and chunk ran on them:

| Stage | Count |
|---|---|
| Page URLs kept from discovery | 5 (limit reached) |
| Fetched and saved (HTTP 200, no redirects) | 5 |
| Skipped / failed fetches | 0 / 0 |
| Documents extracted | 5 |
| Passages indexed | 38 |
| Passages with a fresh E5 embedding | 38 |

So the current index covers **5 TK care-insurance pages**, a deliberately small sample
for building and measuring the pipeline. It is not TK's full site. An unprefixed discovery
preview returned only `/karriere/` (careers) URLs first, which is why the prefix filter
exists.

## Not covered yet

- Linked PDFs (with page numbers), and a crawl beyond the 5-page sample.
- Persisted crawl state for resuming, and "ready for extraction" markers.
- A per-insurer status report of discovered, fetched, indexed, skipped, pending and failed
  URLs across stages (each command reports its own stage today).
- The other two insurers.
