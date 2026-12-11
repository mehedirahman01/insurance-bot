# Crawl scope and measured coverage

## Rules

- Start from the insurer's `robots.txt` and its `Sitemap:` entries (sitemap indexes and
  `.xml.gz` files are followed). Only hosts in `allowed_hosts` are requested: for TK,
  `www.tk.de` and `tk.de`.
- Scrapy obeys robots.txt (`ROBOTSTXT_OBEY`), waits 2 seconds between requests, uses one
  request at a time per domain and sends a descriptive user agent.
- Every fetch run is capped by `-a limit=N` (default 5). With `-a records_file=...` the next run
  continues where the last one stopped.
- Redirects are checked against the allowed hosts before they are followed (fetch spider)
  and stopped after 5 hops.
- Only HTML is saved. PDFs and other types are reported as `not_html` and skipped for now.
- Fetched pages are treated as data. Nothing in them is followed as an instruction.

## Which pages are selected

`python -m insurance_bot.crawl select` keeps the sitemap URLs under the member sections in
`insurers.py` (`TK_SECTIONS`) and drops those matching `TK_SKIP_RULES`, such as press, careers,
employer pages, forms, the login area and regional contracts. No page is fetched to decide this.

## Measured coverage (TK, 2026-12-11)

| Stage | Count |
|---|---|
| URLs discovered in 24 sitemap files | 7,287 |
| Selected as member pages | 1,505 |
| Indexed | 1,366 pages, 5,893 passages |
| Redirect to another page | 134 |
| Saved, but only a link list or no text | 5 |
| Failed or pending | 0 |

| Section | Pages indexed |
|---|---|
| Benefits and treatment | 470 |
| Membership and contributions (with family insurance) | 250 |
| Prevention and bonus | 173 |
| Pregnancy, family and children | 93 |
| Online services and contact | 93 |
| Dental | 76 |
| Sick leave and sick pay | 65 |
| Abroad | 45 |
| Insurance card | 43 |
| Long-term care | 42 |
| Copayments and reimbursements | 16 |

| Left out | URLs |
|---|---|
| Outside the selected sections (mostly health encyclopedia, nutrition, sport, stress) | 2,178 |
| Press | 1,527 |
| Employers and partners | 1,282 |
| Forms and apps | 234 |
| Regional contracts | 229 |
| Company pages | 168 |
| Careers | 93 |
| Login area | 39 |
| Lifestyle articles | 17 |
| Other languages | 15 |

## Not covered yet

- Linked PDFs, and TK's English pages (`/en`), which its sitemaps do not list.
- Regional contracts, such as special treatment offers in one federal state.
- Change detection: a saved page is fetched again only if you delete the crawl log.
- The other two insurers.
