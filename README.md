# insurance_bot

A Python chatbot, still in progress, that answers English and German questions about German
statutory health and long-term care insurance, in the browser or in the terminal. It answers from
the official public pages (and later the PDFs) of three German insurers. **TK (Techniker
Krankenkasse)** is the first insurer. The other two will be added through configuration.

This is a learning and portfolio project. It is not affiliated with any insurer and gives
no insurance advice.

## Live demo

**[Open the live demo](https://insurance-bot-1061778970809.europe-west1.run.app)**

The demo is the TK chat page, hosted on Google Cloud Run with the index in Neon PostgreSQL.

- **Languages:** English and German, detected from each message.
- **Answers:** Claude Haiku, with citations to official TK pages, up to 25 answers a day.
- **After the daily limit:** free search of TK's pages until midnight (Europe/Berlin).
- **Start-up:** after a quiet period, the page opens in about 4 seconds, and the first answer can take about 35 seconds longer.

Setup and costs are described in [docs/cloud-run.md](docs/cloud-run.md).

## Current scope

| Stage | Status |
|---|---|
| Sitemap discovery from robots.txt, path prefix filter | done |
| Resumable, polite HTML crawl of member pages, with a coverage report | done (TK, HTML only) |
| Offline extraction of title and structured text | done |
| Heading-aware chunking with stable IDs and content hashes | done |
| PostgreSQL index, German keyword search, insurer filter | done |
| Multilingual vector search (pgvector + E5) | done |
| Bilingual retrieval benchmark (5 EN/DE questions) + notebook | done |
| Hybrid search (keyword + vector) | done, used by `ask` |
| Claude turns questions into German search queries | done (`ask`; the benchmark has its own version) |
| `ask` command: short cited answers, follow-up questions (Claude + Pydantic) | done (TK) |
| Chat page: live answers with follow-ups, free source search | done (TK) |
| Hosting: public demo on Cloud Run with Neon (scales to zero) | live, Haiku answers on (50 calls a day) |
| Hosting alternative: Docker Compose on a VPS with HTTPS and a reviewer login | ready, not deployed |
| Answer-quality evaluation (20 cases, manual review) | done (TK) |
| PDFs, TK's English pages | later |
| Other two insurers, Langfuse tracing, Airflow scheduling | later |

## Architecture and data flow

### Indexing

```mermaid
flowchart TD
    A["TK robots.txt and sitemaps"] --> B["Scrapy sitemap spider<br/>and crawl select"]
    B --> C["Scrapy fetch spider<br/>raw HTML pages"]
    C --> D["Article extraction"]
    D --> E["Heading-aware passages"]
    E --> F["German full-text index<br/>index load"]
    E --> G["E5 embeddings<br/>index embed"]
    F --> H[("PostgreSQL with pgvector<br/>local Docker")]
    G --> H
    H -- "deploy/dump.sh" --> I["Prebuilt index dump"]
    I -- "restore-neon.sh" --> J[("Neon PostgreSQL<br/>live demo")]
```

The live demo does not crawl TK. It searches the prebuilt index from the local database,
restored once into Neon.

### Chat

```mermaid
flowchart TD
    M["Message in English or German"] --> APP["Python app on Cloud Run<br/>detects the language"]
    APP --> P{"Which path?"}
    P -- "greeting, thanks, help" --> T["Local reply<br/>no Claude call"]
    P -- "source search" --> S["Free source search<br/>up to 5 TK pages"]
    P -- "live answer" --> L{"Live on and<br/>calls left today?"}
    L -. "no" .-> S
    L -- "yes" --> Q["Haiku rewrites the query<br/>follow-up, German search terms"]
    Q --> R["Hybrid retrieval<br/>E5 and German full text"]
    R -- "passages found" --> W["Haiku writes the answer<br/>from the passages only"]
    R -. "nothing found" .-> O3
    W --> V{"Citation validation"}
    V --> O1["Cited answer"]
    V --> O2["Follow-up question"]
    V --> O3["Insufficient evidence"]
    V -. "invalid citations" .-> X["Answer withheld"]
```

The `ask` command runs the same live path in the terminal, with `claude-opus-5-5` as its default
answer model. Without `--live`, or once the daily limit is reached, the chat offers free source
search instead of an answer.

Each indexing stage reads the previous stage's file, so you can re-run and inspect the stages
one at a time. Everything under `data/` is generated locally and never committed. Details are in
`docs/`: [data model](docs/data-model.md), [design decisions](docs/design-decisions.md),
[crawl scope and coverage](docs/crawl-scope.md), the
[retrieval benchmark](docs/retrieval-benchmark.md), and the
[answer-quality evaluation](docs/answer-evaluation.md).

## Prerequisites

- Python 3.11 or newer (tested on 3.11 and 3.13 in CI, developed on 3.14)
- macOS or Linux shell (Windows: use `.venv\Scripts\activate`)
- Docker Desktop, or Docker Engine with Compose, for PostgreSQL
- Internet access to `www.tk.de` (crawl) and `huggingface.co` (first `embed` downloads about 470 MB)
- An Anthropic account for `ask` and live answers in the chat page (optional if you only crawl, index and search)

## Environment variables

Copy `.env.example` to `.env` and change the password. `.env` is ignored by Git. Variables
already exported in your shell take precedence over `.env`.

| Variable | Used by | Example |
|---|---|---|
| `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_DB` | Docker Compose | `insurance_bot`, your password, `insurance_bot` |
| `POSTGRES_PORT` | Docker Compose (host port) | `5433` |
| `DATABASE_URL` | Python commands | `postgresql://insurance_bot:<password>@localhost:5433/insurance_bot` |
| `ANTHROPIC_API_KEY` | `ask`, benchmark rewrite method (or use `ant auth login`) | unset |
| `INSURANCE_BOT_DAILY_CALLS` | `ask` and evaluations: most Claude calls per day (default 20) | `20` |
| `INSURANCE_BOT_WEB_DAILY_CALLS` | chat page: most Claude calls per day (default 50) | `50` |
| `INSURANCE_BOT_WEB_USAGE_PATH` | chat page: usage log file, or `postgres` to keep it in the database (the hosted demo does) | `data/web_usage.sqlite` |
| `INSURANCE_BOT_MAX_OUTPUT_TOKENS` | all Claude calls: most output tokens each (default 4000) | `4000` |
| `INSURANCE_BOT_DEMO_MODEL` | chat page: answer model, set on the server only | `claude-haiku-5-5` |
| `TEST_DATABASE_URL` | opt-in database tests | same as `DATABASE_URL` |
| `RUN_MODEL_TESTS` | opt-in real-model tests | `1` |

## Open the chat page

If the index is already built, this is all you need. First start Docker Desktop and wait until it
says it is running. Then open a terminal and run:

```bash
cd ~/insurance_bot                     # go to the project folder
source .venv/bin/activate              # use the project's Python
docker compose up -d                   # start the database
python -m insurance_bot.web --live     # start the chat with live answers
```

After a few seconds it prints an address. Open <http://localhost:8000> in your browser. Keep the
terminal open while you chat, and press Ctrl+C in it to stop. If port 8000 is taken, add
`--port 8001`. Without `--live`, the page only searches TK's pages and can't make any paid call.

**Chatting.** Write as you would to a support agent, in English or German. Greetings, thanks and
"What can you help with?" are answered on your computer, for free. Follow-ups such as "What if I need
it tomorrow?" are understood from the last three turns, and a new topic starts fresh. Questions about
your own case ("Where is my card?") get the official TK channel to check it, because the bot can't see
member accounts. **New chat** clears everything. The reply language is detected from each message; the
settings menu can fix it to English or German.

**Free source search.** In the settings, **Source search** lists up to five official TK pages, each
with an excerpt and none of them twice. It also appears as a button when live answers are off or used up. On the 25 answerable
evaluation questions, the right page was first for 16 and in the top five for 24. The word list it uses for
English questions (`ask/local_search.py`) was written with those questions in mind, so expect weaker results on new ones.

What protects your credit in the chat:

| Protection | How it works |
|---|---|
| Daily limit | 50 Claude calls a day (25 answers), in its own log (`data/web_usage.sqlite`, or the Neon database for the hosted demo), separate from `ask` and evaluations. One answer takes two calls: understanding the message with the chat so far, then the answer. Failed calls count. The count survives restarts and resets at midnight. |
| Haiku only | Both calls use `claude-haiku-5-5`. Only the server can change the answer model (`INSURANCE_BOT_DEMO_MODEL`). The page can't choose a model, and there is no fallback to a larger one. |
| Bounded input | Messages up to 500 characters, the last 3 turns (answers cut to 600 characters) for the first call only, and at most 16,000 characters of TK passages for the answer. A passage whose full text is inside another one is not sent twice. |
| Bounded output | At most 800 output tokens for the first call and 2,500 for the answer, thinking included. |
| No retries | A failed call is not repeated automatically. |

Change the limit with `INSURANCE_BOT_WEB_DAILY_CALLS` in `.env`. It limits calls, not dollars, so also set a
spending limit in the Claude Console. To see what was used (model and tokens, never your questions):

```bash
sqlite3 -header -column data/web_usage.sqlite "SELECT started_at, purpose, model, outcome, input_tokens, output_tokens FROM calls ORDER BY id DESC LIMIT 20"
```

The file appears after the first paid call. `ask` and the evaluation use `data/api_usage.sqlite` and
`INSURANCE_BOT_DAILY_CALLS` (default 20) instead.

To put the chat online, see [docs/cloud-run.md](docs/cloud-run.md)
(Cloud Run and Neon, scales to zero) or [docs/deployment.md](docs/deployment.md) (one VPS with Docker Compose).

## Quick start from a fresh clone

Run everything from the project root, the folder that contains `pyproject.toml`.

```bash
# 1. Install
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -e ".[test,embeddings,llm,web]"
python -m pytest                       # offline tests, no network

# 2. Start PostgreSQL 17 + pgvector on localhost:5433
cp .env.example .env                   # then edit POSTGRES_PASSWORD and DATABASE_URL
docker compose up -d
docker compose ps                      # wait for (healthy)

# 3. Choose TK's member pages and crawl them (robots.txt obeyed, 2 s between requests).
#    Each fetch run continues where the last one stopped. All 1,505 pages take about an hour.
scrapy runspider src/insurance_bot/crawl/tk_sitemap_spider.py -a limit=100000 -O data/sitemap_urls.jsonl
python -m insurance_bot.crawl select --insurer tk
scrapy runspider src/insurance_bot/crawl/tk_fetch_spider.py \
  -a urls_file=data/discovered.jsonl -a records_file=data/records.jsonl -a limit=250
# repeat the last command until it reports 0 left for the next run

# 4. Extract, chunk, index and embed
python -m insurance_bot.extract.cli
python -m insurance_bot.chunk.cli
python -m insurance_bot.index load
python -m insurance_bot.index embed    # first run downloads the E5 model, about 3 minutes
python -m insurance_bot.crawl status   # discovered, indexed, skipped, failed, pending

# 5. Search (German keyword search, then multilingual vector search)
python -m insurance_bot.index search "nahe Angehörige Pflegezeit" --insurer tk --limit 5
python -m insurance_bot.index search "Who counts as a close relative for care leave?" --insurer tk --mode vector

# 6. Ask a question (needs Anthropic credentials)
ant auth login                         # or set ANTHROPIC_API_KEY in .env
python -m insurance_bot.ask "Who counts as a close relative for care leave?" --insurer tk

# 7. Or chat in the browser (50 paid calls a day; leave out --live for free source search)
python -m insurance_bot.web --live

# 8. Benchmark (add --skip-rewrite if you have no Anthropic credentials)
python -m insurance_bot.eval.retrieval benchmarks/tk_bilingual_retrieval.json --skip-rewrite
```

Use `-O` only where shown, because it overwrites its output file. For a quick try, stop after one
batch: the bot then knows the long-term care pages and part of the sick pay section. TK's site changes
over time, so a new crawl may find different pages. If an expected benchmark passage
is missing, the benchmark stops and names the case. The benchmark's five pages are listed
by URL in `benchmarks/tk_bilingual_retrieval.json`.

## Ask a question

```bash
# The language is detected from the question
python -m insurance_bot.ask "Who counts as a close relative for care leave?" --insurer tk
python -m insurance_bot.ask "Wie lange dauert es nach dem Antrag, bis mein Pflegegrad feststeht?" --insurer tk

# Too short to detect, so choose the language yourself
python -m insurance_bot.ask "Pflegekurs Kosten" --insurer tk --lang de
```

Verified outputs from 2026-12-11. The wording varies between runs.

A conditional answer (`"Zahlt die TK eine Zahnspange?"`):

```
Ja, die TK zahlt eine Zahnspange (kieferorthopädische Behandlung), wenn sie medizinisch notwendig ist, wobei es auf Ihr Alter zu Beginn der Behandlung ankommt. Bei Kindern und Jugendlichen unter 18 Jahren übernimmt die TK die Kosten, wenn die Kieferorthopädin oder der Kieferorthopäde mindestens den Schweregrad 3 (KIG 3) feststellt; Zusatzleistungen zahlen Sie selbst. Sind Sie zu Beginn der Behandlung älter als 18, zahlt die TK nur bei schweren Kieferanomalien, die zugleich eine kieferchirurgische Maßnahme erfordern. [1]

Quellen:
[1] Kieferorthopädische Behandlung
    https://www.tk.de/techniker/versicherung/tk-leistungen/zaehne/kieferorthopaedische-behandlung_2000876
```

A question that needs a detail (`"How much will I pay TK each month?"`) ends with one follow-up
question. In a terminal you can type the reply, and the bot answers again:

```
Are you insured with TK as an employee, self-employed person, pensioner, or something else?
```

A question the index can't answer (`"Does TK pay for laser eye surgery?"`):

```
The indexed TK pages don't contain enough evidence to answer this question.
The passages do not say whether TK covers laser eye surgery; they only mention outpatient eye operations in general and subsidies for glasses and contact lenses.
```

**Coverage:** only TK, 1,366 public member pages (5,893 passages) on benefits and treatment,
copayments and reimbursements, membership, family insurance and contributions, the insurance card,
sick leave and sick pay, dental, pregnancy and children, treatment abroad, prevention, online
services and long-term care. PDFs, TK's English pages and TK's health encyclopedia are not included.
See [docs/crawl-scope.md](docs/crawl-scope.md).

How it works:

1. **Language.** Function words ("the", "how", "der", "wie") are counted locally, with no
   API call. Very short, mixed or other-language questions are not guessed: the command
   asks for `--lang en` or `--lang de`. `--lang` always skips detection. Languages close to
   German, such as Dutch, can occasionally be mistaken for it.
2. **Search.** Claude Haiku writes a German question and a few official keywords, because
   members say "Zahnspange" where TK writes "Kieferorthopädie". A German question is also searched in
   its own words. Each query runs a hybrid search: E5 vectors and German full text, combined.
   The bot keeps the 12 best passages. If three or more come from one page, it reads the rest of
   that page too.
3. **Answer.** Claude answers the original question from those passages only, or asks one
   follow-up question, or says the evidence is not sufficient. Every sentence must cite a supplied
   passage, or the answer is rejected. Titles and URLs come from the database, not from
   the model. This proves that a source exists, not that it supports the sentence, so check the
   source before relying on an answer.

Options: `--verbose` shows the search query and retrieved passages on stderr.
`--answer-model` (default `claude-opus-5-5`) and `--rewrite-model` (default
`claude-haiku-5-5`) change the Claude models. The daily call limit applies here too. Your question and the retrieved passages are sent
to the Anthropic API. The same command is installed as `insurance-bot-ask`.

Exit codes: `0` answer, follow-up question or insufficient evidence, `1` a stage failed (the message starts with
`Database`, `Embedding`, `Query rewrite`, `Claude API` or `Answer validation error`), `2` the
question, insurer or language needs fixing.

## Example query

Where does the "close relatives" passage rank for a German and an English question, in
keyword and vector search? (After step 4 of the quick start.)

```bash
python -m insurance_bot.index compare \
  "Wer zählt bei der Pflegezeit als naher Angehöriger?" \
  "Who counts as a close relative for care leave?" \
  --insurer tk --heading "Wer sind nahe Angehörige?" --top 5
```

Output from an early 5-page sample (38 passages). The ranks differ with the full index:

```
Rank of "Wer sind nahe Angehörige?" in the top 5 (tk):

Wer zählt bei der Pflegezeit als naher Angehöriger?
  keyword  rank 1   top result: Wer sind nahe Angehörige?
  vector   rank 1   top result: Wer sind nahe Angehörige?

Who counts as a close relative for care leave?
  keyword  miss     top result: (no results)
  vector   miss     top result: Voraussetzungen für Pflege-Unterstützungsgeld
```

The German question finds the passage in both modes. The English question misses it,
which is what the benchmark measures. Loading the model may also print a Hugging Face
"unauthenticated requests" notice and a progress bar on stderr. Both are harmless.

## Pipeline commands in detail

### Preview TK sitemap discovery

```bash
scrapy runspider src/insurance_bot/crawl/tk_sitemap_spider.py
scrapy runspider src/insurance_bot/crawl/tk_sitemap_spider.py -a limit=20
scrapy runspider src/insurance_bot/crawl/tk_sitemap_spider.py -a prefix=/techniker
```

It reads `https://www.tk.de/robots.txt`, follows the `Sitemap:` entries and any sitemap
indexes, and prints up to `limit` unique page URLs (default 5). Only robots.txt and
sitemap files are downloaded. The pages are not fetched and nothing is saved.

`-a prefix=/techniker` keeps only pages whose path is `/techniker` or below it
(`/techniker/...`). It does not match `/techniker-magazin`. Pages outside the prefix
don't count toward the limit. All sitemaps are still read, whatever the prefix.

Add `-L INFO` to see each request and the crawl statistics.

### Download a small batch of discovered pages

This takes two steps with the same prefix: discovery saves its URLs to a file, and the fetch
command downloads them. It skips `crawl select`, which the quick start uses to keep only member
pages, so use it for small tests.

```bash
scrapy runspider src/insurance_bot/crawl/tk_sitemap_spider.py -a prefix=/techniker -a limit=5 -O data/discovered.jsonl
scrapy runspider src/insurance_bot/crawl/tk_fetch_spider.py -a urls_file=data/discovered.jsonl -a limit=5 -O data/records.jsonl
```

The fetch command downloads at most `limit` pages (default 5) and obeys robots.txt. It only
requests TK hosts and checks every redirect before following it. Each HTML page is saved
under `data/raw/tk/`, with one line in `data/records.jsonl` for each saved file. At the end
it prints a report:

- **Saved**: the HTML file and its metadata record were written.
- **Skipped**: the spider chose not to fetch or save the page. Reasons are `robots_txt`, `out_of_scope`,
  `out_of_scope_redirect` and `not_html` (for example a PDF; PDFs come later).
- **Failed**: the spider tried, and the request failed, for example `http_404` or `TimeoutError`.

Check that every record points at a real file:

```bash
python -c "import json, pathlib; [print(r['raw_path'], pathlib.Path(r['raw_path']).is_file()) for r in map(json.loads, open('data/records.jsonl'))]"
```

Resumable crawl: with `-a records_file=data/records.jsonl` instead of `-O`, saved pages are
appended to that file, and skipped or failed ones to `data/records-problems.jsonl`. Pages that are
already finished are not requested again, and a failed page is tried up to three times. Delete both
files to fetch everything again. `python -m insurance_bot.crawl status --list "fetch failed"` lists
the affected URLs.

### Extract text from saved pages (offline)

```bash
python -m insurance_bot.extract.cli
```

This reads `data/records.jsonl` and opens each record's `raw_path`. It finds the main article
(for TK: `<main id="tkde-maincontent">`) and writes one line per page to
`data/extracted/documents.jsonl` with `insurer_id`, `source_url`, `final_url`, `raw_path`,
`title` and `text`. It uses no network.

In `text`, headings become `#`/`##`/`###` lines and list items become `-` or `1.` lines.
Navigation, header, footer, breadcrumbs, scripts, forms, feedback boxes and cookie banners
are removed. Per-insurer content and removal rules live in `src/insurance_bot/insurers.py`.

At the end it prints separate counts: extracted, missing files (the `raw_path` doesn't
exist), empty text (nothing left after cleaning) and invalid records (lines it couldn't
read). One bad record doesn't stop the batch.

Options: `--records PATH`, `--out PATH`, `--base-dir DIR`. After `pip install -e .` the same
command is also available as `insurance-bot-extract`.

### Split documents into passages (offline)

```bash
python -m insurance_bot.chunk.cli
```

This reads `data/extracted/documents.jsonl` and writes `data/chunks/passages.jsonl`, one
passage per line. Each section under a `#` heading becomes a passage that starts with that
heading, in page order. A list stays with the sentence right before it. A section longer than
`--max-chars` (default 1200) is split at paragraph boundaries, then at sentences if needed,
and every part repeats the heading.

Each passage has `chunk_id`, `insurer_id`, `source_url`, `final_url`, `title`, `heading`,
`heading_path` (all headings above it), `chunk_index`, `text` and `content_hash`.
`chunk_id` looks like `tk-<12 characters from the URL hash>-<position>`, so running the
command again on the same input gives the same IDs and the same file.

Options: `--documents PATH`, `--out PATH`, `--max-chars N`. After `pip install -e .` the same
command is also available as `insurance-bot-chunk`.

### PostgreSQL setup

```bash
cp .env.example .env        # then change POSTGRES_PASSWORD and the password in DATABASE_URL
docker compose up -d        # starts PostgreSQL 17 with pgvector on localhost:5433
docker compose ps           # wait until STATUS shows (healthy)
```

All settings come from `.env`, which Git ignores. Docker Compose reads the `POSTGRES_*` values.
The Python commands read `DATABASE_URL`, and a value already exported in your shell wins
over `.env`. The data lives in the `postgres-data` Docker volume. `docker compose down` stops
the database and keeps the data. `docker compose down -v` deletes it.

#### Upgrading an existing database to pgvector

If you started the database before vector search was added (image `postgres:17`), switch
images without losing data:

```bash
docker compose pull          # downloads pgvector/pgvector:pg17
docker compose up -d         # recreates the container, reuses the postgres-data volume
docker compose ps            # wait for (healthy)
python -m insurance_bot.index search "Pflegezeit" --insurer tk --limit 1   # your rows are still there
```

Both images run PostgreSQL 17, so the data files are compatible. Don't run
`docker compose down -v`: `-v` deletes the volume. The `vector` extension and the
`passage_embeddings` table are created the first time you run `embed`.

### Index passages and search (German full-text)

```bash
python -m insurance_bot.index load
python -m insurance_bot.index search "nahe Angehörige Pflegezeit" --insurer tk --limit 5
```

`load` reads `data/chunks/passages.jsonl` (change it with `--passages PATH`) into the
`passages` table. It keeps every passage field and builds a German `tsvector`: the title
weighs most, then the headings, then the body. Running it again is safe:

- Unchanged passages are left alone, so a second import of the same file changes nothing.
- Each document in the file counts as complete. In one transaction per document, changed
  passages are updated, new ones are inserted and passages that are no longer there are
  deleted. If something fails, that document keeps its old passages.
- Documents that are not in the file are not touched.

It prints `+inserted ~updated =unchanged -deleted` per document, plus the row count
before and after.

`search` only searches the given `--insurer`. Results are ranked with `ts_rank_cd` and show
the heading, an excerpt with matches in `**bold**` and the final URL. It first requires
all words to match. If nothing does, it tries any word and says so.

### Multilingual vector search (pgvector)

Model: **`intfloat/multilingual-e5-small`**, which gives **384-dimensional** vectors.

- It is trained for search in about 100 languages, so an English question can find a
  German passage.
- With about 118M parameters, it runs on a laptop CPU, and no GPU is needed.
- It is MIT-licensed.

E5 expects `query: ` in front of questions and `passage: ` in front of the texts being
searched. The code adds these. Each passage is embedded as `passage: <title>` plus a newline
and the passage text, and vectors are normalized, so search uses cosine distance.

```bash
python -m insurance_bot.index embed
python -m insurance_bot.index search "Who counts as a close relative for care leave?" --insurer tk --mode vector
```

The first `embed` downloads the model into `~/.cache/huggingface`, outside the repo.
Embeddings go into `passage_embeddings` with the `model_id` and the passage's `content_hash`.

- Running `embed` again skips passages whose embedding is still fresh.
- An embedding is fresh when its content hash matches and it is newer than the passage's
  last change.
- After `load` changes a passage, its old embedding is left out of vector search until
  `embed` runs again. The search output says how many passages were left out.
- Deleted passages lose their embeddings automatically.

`search --mode keyword` (the default) is the unchanged German full-text search, kept as a
baseline. `--mode hybrid` combines both, as `ask` does. To see where one passage ranks in both modes:

```bash
python -m insurance_bot.index compare \
  "Wer zählt bei der Pflegezeit als naher Angehöriger?" \
  "Who counts as a close relative for care leave?" \
  --insurer tk --heading "Wer sind nahe Angehörige?" --top 5
```

### Fetch one TK page

```bash
scrapy runspider src/insurance_bot/crawl/tk_page_spider.py -a url="https://www.tk.de/..." -O data/records.jsonl
```

This saves the raw HTML under `data/raw/tk/` and writes one JSON record with
`insurer_id`, `source_url` (the URL requested), `final_url` (after redirects),
`http_status`, `content_type` and `raw_path`.
Check that the record points at a real file:

```bash
python -c "import json, pathlib; r = json.loads(open('data/records.jsonl').readline()); print(r['raw_path'], pathlib.Path(r['raw_path']).is_file())"
```

## Bilingual retrieval benchmark

```bash
python -m insurance_bot.eval.retrieval benchmarks/tk_bilingual_retrieval.json
```

This compares four retrieval methods on five reviewed English/German question pairs (top
5, insurer `tk`): English vector search, German keyword search, German vector search, and
German vector search on a German query that Claude writes from the English question. It
prints each expected passage's rank, or a miss with the actual top result, and top-1/top-5
totals. Each run is saved to `data/eval/` with a UTC timestamp. Before it runs, the
passages must be loaded and embedded, and the benchmark file must have
`"status": "reviewed"`.

The rewrite method needs the `llm` extra and Anthropic credentials. Each run makes five
short calls to `claude-haiku-5-5` (about $0.0002 in total):

```bash
python -m pip install -e ".[llm]"
ant auth login   # or set ANTHROPIC_API_KEY in .env
```

Add `--skip-rewrite` to run the three methods that need no LLM. The method table, rules
and results so far are in [docs/retrieval-benchmark.md](docs/retrieval-benchmark.md).

### Compare saved runs in Jupyter

```bash
python -m pip install -e ".[notebooks]"
jupyter lab notebooks/retrieval_benchmark_runs.ipynb
```

The notebook reads every `data/eval/*.json` file and shows top-1/top-5 totals, per-question
ranks per run, and the misses with their actual top results. It reports retrieval on five
questions only. Clear its outputs before committing:

```bash
jupyter nbconvert --clear-output --inplace notebooks/retrieval_benchmark_runs.ipynb
```

## Answer-quality evaluation

```bash
python -m insurance_bot.eval.answers check     # free: are the expected passages still indexed?
python -m insurance_bot.eval.answers run       # paid Claude calls: 26 answers, 26 query rewrites
python -m insurance_bot.eval.answers report data/eval/answers/<run>.json
```

This runs the 26 questions of 20 cases through the same pipeline as `ask` and saves the answers with a blank
review file. A run needs 52 calls, more than the default daily limit, so it refuses to start unless you
raise `INSURANCE_BOT_DAILY_CALLS`. Score the review file by hand, then `report` builds a per-question table. Rubric
and results are in [docs/answer-evaluation.md](docs/answer-evaluation.md).

## Tests

```bash
python -m pytest                       # default: offline, synthetic fixtures, no paid calls
```

Database tests run only when `TEST_DATABASE_URL` is set. Each test uses its own temporary
schema, which is dropped afterwards:

```bash
TEST_DATABASE_URL="$(grep ^DATABASE_URL= .env | cut -d= -f2-)" python -m pytest -m postgres
```

Real-model tests download the E5 model and run only when you ask for them:

```bash
RUN_MODEL_TESTS=1 python -m pytest -m model
```

No test calls the Anthropic API. The rewriter, `ask` and the chat page are tested with fakes.

GitHub Actions (`.github/workflows/tests.yml`) runs the offline tests on Python 3.11 and
3.13, and the database tests against a `pgvector/pgvector:pg17` service container. Model
tests are not run in CI.

## Project layout

```
src/insurance_bot/
  insurers.py              per-insurer settings (hosts, robots.txt, extraction rules)
  config.py                .env loading, DATABASE_URL, hiding secrets in errors
  crawl/sitemaps.py        pure robots.txt, sitemap XML and path-prefix helpers
  crawl/scope.py           choose member pages by URL rules
  crawl/__main__.py        crawl command: select / status
  crawl/storage.py         resumable crawl log, save raw HTML, build metadata records, read discovery files
  crawl/tk_sitemap_spider.py  sitemap discovery (optional prefix filter)
  crawl/tk_fetch_spider.py    bounded download of discovered pages
  crawl/tk_page_spider.py  fetch one page, save raw HTML + JSON record
  extract/html_text.py     pure HTML -> title + structured text
  extract/cli.py           extraction command (records.jsonl -> documents.jsonl)
  chunk/passages.py        pure heading-aware chunking and chunk IDs
  chunk/cli.py             chunking command (documents.jsonl -> passages.jsonl)
  index/passages_file.py   read and check passages.jsonl (no database)
  index/db.py              PostgreSQL schema, safe re-indexing, German keyword search
  index/embeddings.py      E5 model wrapper and input formats
  index/vectors.py         pgvector storage, freshness checks, vector search
  index/hybrid.py          keyword + vector search combined
  index/__main__.py        index command: load / embed / search / compare
  ask/language.py          local English/German detection
  ask/queries.py           question -> German search queries
  ask/answer.py            answer request, Pydantic schema, citation checks, output
  ask/pipeline.py          question -> search query -> passages -> cited answer
  ask/evidence.py          drop repeated passages before they are sent to Claude
  ask/local_search.py      free source search without Claude
  ask/errors.py            errors labelled by stage
  ask/__main__.py          ask command
  llm.py                   Claude client with daily limit and usage log
  web/__main__.py          chat page command and server
  web/app.py               HTTP routes, input checks, security headers
  web/chat.py              chat messages -> data for the page
  web/production.py        hosted chat server (Cloud Run or VPS), login and port settings
  web/static/              the page itself (HTML, CSS, JavaScript)
  web/saved_examples.json  earlier answers shown as examples
  eval/retrieval.py        bilingual retrieval benchmark
  eval/rewrite.py          Claude rewrite of English questions into German queries
  eval/answers.py          answer-quality evaluation of the ask command
  eval/compare_runs.py     pure helpers to compare saved benchmark runs
benchmarks/                benchmark questions, expected passages and facts (no TK text)
deploy/                    index dump and restore, Cloud Run and VPS scripts
docs/                      data model, design decisions, crawl scope, benchmark, evaluation, hosting
notebooks/                 Jupyter analysis of saved benchmark runs
tests/                     pytest tests with synthetic fixtures
.github/workflows/         CI
compose.yaml               local PostgreSQL + pgvector
compose.prod.yaml          hosting alternative: chat, database and HTTPS on one VPS
Dockerfile                 image of the hosted chat
.env.example               settings template (copy to .env)
data/                      everything generated locally, ignored by Git
```

## Crawling rules and source content

All spiders obey robots.txt, wait 2 seconds between requests, send a descriptive user
agent, and only request the hosts listed for the insurer in `insurers.py`. The fetch
spider also checks every redirect before following it. Downloaded pages, extracted text,
passages and results stay in `data/` and are not part of this repository. TK content
belongs to TK. Run your own crawl to reproduce the index.
