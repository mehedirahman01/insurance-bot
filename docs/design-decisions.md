# Design decisions

Short notes on choices that are not obvious from the code.

- **One pipeline, per-insurer configuration.** Hosts, robots.txt URL, content XPaths,
  removal rules and title suffixes live in `src/insurance_bot/insurers.py`. Adding an
  insurer should mean a new config entry, not new crawl code (the spiders are still
  TK-named and will be generalized with the second insurer).
- **Files between stages.** Each stage writes JSONL, so stages can be re-run and inspected
  separately, and tests can use small synthetic files. Parsing and transformation code
  (`sitemaps.py`, `html_text.py`, `passages.py`, `passages_file.py`, `compare_runs.py`) has
  no network, file or database access.
- **Redirects are followed by hand in the fetch spider.** Scrapy's offsite filter drops
  off-site redirects without reporting them. The fetch spider checks every `Location`
  against the insurer's hosts first and reports out-of-scope redirects as skipped.
- **Heading-aware chunks.** A passage never crosses a heading, a list stays with the
  sentence that introduces it, and split parts repeat the heading, so qualifications stay
  with the passage they belong to.
- **Per-document transactions.** `index load` replaces one document's passages in a single
  transaction: unchanged passages are left alone, changed ones updated, missing ones
  deleted. A failure leaves that document's previous passages searchable.
- **Insurer filter before ranking.** Keyword and vector search both filter by `insurer_id`
  in SQL before ordering, so another insurer's passages can never take a top slot.
- **E5 small for vectors.** `intfloat/multilingual-e5-small` (384 dimensions, MIT) is
  multilingual, CPU-friendly and good enough to compare against keyword search. Embeddings
  are tied to `model_id` and `content_hash`, so changing the model or the text forces a
  re-embed instead of mixing stale vectors.
- **German as the retrieval language.** The sources are German. The benchmark showed that
  German queries retrieve better than English ones, so an LLM rewrite into German is
  measured (`en_rewrite_de_vector`). Answers must still be in the user's language.
- **Claude Haiku for the rewrite.** The rewrite is a short, cheap task. The default model
  is `claude-haiku-5-5`, and `--rewrite-model` changes it. The SDK is an optional extra,
  and default tests use a stub, so no test needs a key or makes a paid call.
- **Function-word language detection.** `ask` counts common English and German function
  words. It needs no dependency or API call and abstains when the evidence is thin or mixed.
  Statistical detectors handle more languages but tend to guess on short questions.
- **A citation for every statement.** Claude returns statements with short IDs (`S1`, `S2`, ...)
  as structured output. Python resolves them to retrieved passages and rejects the whole
  answer if any ID is unknown or missing. URLs are never sent to the model. Whether a
  passage really supports a statement still needs evaluation.
- **Opus for answers, Haiku for rewrites.** Keeping conditions and noticing missing evidence
  is harder than translating a query. `--answer-model` changes it.
- **An append-only crawl log instead of a crawl database.** One line per finished page is enough to
  resume after an interruption, and it can be read with any text tool.
- **Two kinds of query.** Members and TK use different words. One query is the member's question and
  one is official keywords. Results take turns, so a weak query can't push out a strong one. The
  insurer's name is removed first: it matches every page, and once sent a sick pay question to TK's
  join-us page.
- **Hybrid ranking by position.** Reciprocal rank fusion combines keyword and vector results by rank,
  because their scores are on different scales. In the keyword part, rare words count more.
- **Read the rest of a well-matching page.** TK often spreads one answer over sections, such as how
  long sick pay lasts and how much it is. If three or more hits come from one page, all of it is read.
- **Invisible characters are removed.** TK uses soft hyphens inside words, which split them for search.
- **Three outcomes.** An answer, one follow-up question, or insufficient evidence. If only two or
  three situations matter, such as child or adult, the bot answers each instead of asking.
- **No source text in Git.** Raw HTML, extracted text, passages and results stay in
  `data/`. Benchmarks reference passages by heading and URL only.
