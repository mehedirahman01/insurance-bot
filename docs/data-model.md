# Data model

Each pipeline stage reads the previous stage's file and writes its own. Everything under
`data/` is generated locally and ignored by Git.

| Stage | Command | Output | One record per |
|---|---|---|---|
| Discovery | `tk_sitemap_spider.py -O data/sitemap_urls.jsonl` | `data/sitemap_urls.jsonl` | page URL found in a sitemap |
| Select | `python -m insurance_bot.crawl select` | `data/discovered.jsonl` | page URL to crawl |
| Fetch | `tk_fetch_spider.py -a records_file=data/records.jsonl` | `data/raw/tk/<hash>.html` + `data/records.jsonl` | saved HTML page |
| Extract | `python -m insurance_bot.extract.cli` | `data/extracted/documents.jsonl` | page with usable text |
| Chunk | `python -m insurance_bot.chunk.cli` | `data/chunks/passages.jsonl` | passage |
| Index | `python -m insurance_bot.index load` | PostgreSQL table `passages` | passage |
| Embed | `python -m insurance_bot.index embed` | PostgreSQL table `passage_embeddings` | passage and model |
| Benchmark | `python -m insurance_bot.eval.retrieval ...` | `data/eval/<name>-<UTC time>.json` | benchmark run |
| Answer evaluation | `python -m insurance_bot.eval.answers run` | `data/eval/answers/<name>-<UTC time>.json` + `-review.json` | question asked |

## Files

- **sitemap_urls.jsonl**: `insurer_id`, `page_url`, `sitemap_url`.
- **discovered.jsonl**: `insurer_id`, `page_url`, `section`.
- **records-problems.jsonl**: skipped and failed requests, with `url`, `outcome` and `reason`. Together
  with `records.jsonl` it is the crawl log that a resumed crawl reads. Both are append-only.
- **records.jsonl**: `insurer_id`, `source_url` (requested), `final_url` (after redirects),
  `http_status`, `content_type`, `raw_path`. Raw files are named by
  `sha256(final_url)[:16]`, so re-fetching a page overwrites its old copy.
- **documents.jsonl**: `insurer_id`, `source_url`, `final_url`, `raw_path`, `title`, `text`.
  In `text`, headings are `#` lines and list items are `-` or `1.` lines.
- **passages.jsonl**: `chunk_id`, `insurer_id`, `source_url`, `final_url`, `title`,
  `heading`, `heading_path`, `chunk_index`, `text`, `content_hash`.
  `chunk_id` is `<insurer>-<sha256(final_url)[:12]>-<chunk_index>`, so the same input always
  gives the same IDs. `content_hash` is the SHA-256 of the passage text.

## Tables

`passages` (primary key `chunk_id`, unique `(insurer_id, final_url, chunk_index)`) keeps
every passage field plus `search_vector`, a German `tsvector` (title weight A, headings B,
body C), and `indexed_at`, which changes only when the passage changes.

`passage_embeddings` (primary key `(chunk_id, model_id)`, foreign key to `passages` with
`ON DELETE CASCADE`) stores `model_id`, the passage `content_hash` it was computed from,
`dimensions`, the pgvector `embedding` and `embedded_at`. An embedding counts as fresh only
if its `content_hash` matches the passage and it is newer than `indexed_at`. Stale
embeddings are left out of vector search until `embed` runs again.

## Benchmark files

`benchmarks/*.json` (versioned) hold questions and expected passages by `heading` and
`final_url` (`chunk_id` for reference), never passage text. Result files in `data/eval/`
hold the summary, every method's rank per question, the searched query and the top result
headings. See `retrieval-benchmark.md`.
