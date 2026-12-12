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
- **One door to the paid API.** Every Claude call goes through `llm.py`, so the daily limit, the
  output limit and the no-retry rule can't be bypassed by another command. A call is booked in
  SQLite before it is made. If the log can't be written, the call is refused.
- **Only exact repeats are dropped.** A passage is left out only if its full wording is inside another
  passage. Similar ones stay, because pages for two care levels differ only in their amounts. Headings
  of a dropped copy are sent along, since they can say whom a rule applies to. On 26 saved
  evaluation questions this removes about 2% of the evidence text, so the cheaper model saves far more.
- **The chat page has no web framework.** It is a small WSGI app: on the Mac on Python's built-in server
  (this computer only), on a server on Waitress behind Caddy. It checks the `Host` and `Origin` headers so
  that other websites can't use it to spend credit.
- **Live answers are a start option, not a setting.** `--live` must be typed at each start, so paid
  calls can't stay on by accident. The page can't choose the model.
- **Chat context goes to the cheap call only.** The first Haiku call, which writes the search queries
  anyway, also sees the last three turns and returns one complete question, plus whether it continues the
  chat. Search and the answer only see that question, so an old topic can't leak into a new one, and the
  larger answer call doesn't pay for the history. The browser keeps the chat; the server stores none.
- **Small talk and language are decided locally.** Greetings, thanks and "What can you do?" are matched
  against a phrase list only when the message contains nothing else, so "Hi, does TK pay for braces?"
  is still answered. Short follow-ups keep the chat's last certain language; a first message that can't
  be told apart uses the browser's language, else English. The bot never asks which language you mean.
- **Account questions get a channel, not a guess.** When the first call marks a question as about the
  member's own records, TK's contact pages are added to the evidence and the page says that the bot
  can't see accounts. The model is told never to guess the state of a case.
- **A separate budget for the hosted chat.** Its own SQLite log and limit (50 calls a day), so reviewers
  can't use up the budget of `ask` or the evaluation, and the other way round. Answers are serialized
  on the server, so two at once can't both pass the check for the last two calls.
- **Caddy and one shared login for hosting.** Caddy gets the HTTPS certificate by itself and checks the
  reviewer login before any request reaches the app. The database has no published port.
- **Cloud Run and Neon for the portfolio demo.** Both scale to zero, so an idle demo costs nothing.
  The E5 model is inside the image, so a cold start downloads nothing. Without Caddy the app checks
  the reviewer login itself, and it refuses to start without one. The daily budget moves from a file
  to PostgreSQL, because containers on Cloud Run come and go.
- **ONNX Runtime instead of PyTorch in the image.** Cloud Run reads image files slowly, and PyTorch with
  its libraries is thousands of them. The image runs the E5 model's official ONNX file, pinned by checksum.
  On 68 test texts its vectors equal PyTorch's to six decimals, so the index stays valid, and 10 of 10 test
  searches returned the same pages. The terminal commands still use sentence-transformers.
