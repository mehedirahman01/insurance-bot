# Insurance Bot

A bilingual assistant for questions about German statutory health and long-term care insurance. The current version covers **Techniker Krankenkasse (TK)** and uses retrieval-augmented generation (RAG) to answer from its public member pages. Ask in English or German to get a concise answer with links to the official sources, or use source search to find the pages directly.

**[Open the live demo](https://insurance-bot-1061778970809.europe-west1.run.app)**

Try “How do I get a replacement TK insurance card?” or “Übernimmt die TK die Kosten für eine professionelle Zahnreinigung?” You can also say “Hi” or “Hallo” to try automatic language detection without using the answer quota.

The demo runs on Google Cloud Run with an index in Neon PostgreSQL. The first request after a quiet period can take longer. Live answers use Claude Haiku, with a shared budget of **50 Claude calls per day**. A typical live answer uses two calls, so the budget covers up to 25 such answers when fully available. Failed calls count. Greetings and source search use no Claude calls. If the daily budget runs out, the chat offers source search until midnight in Europe/Berlin.

## Scope

The [December 2026 crawl](docs/crawl-scope.md) indexed **1,366 TK pages** and produced **5,893 passages**. Coverage includes topics such as membership, contributions, health benefits and long-term care. The index covers selected public German HTML pages. PDFs, TK’s English pages and its health encyclopedia are outside that crawl.

This is an independent portfolio project. It has no access to member accounts or claim status. For a decision about your own coverage, check the linked TK source or contact TK.

## Architecture and data flow

### Build the index

```mermaid
flowchart TD
    TK["TK robots.txt and sitemaps"] --> Crawl["Scrapy discovers and fetches member pages"]
    Crawl --> Extract["Extract article text and headings"]
    Extract --> Split["Split articles into passages"]
    Split --> Terms["German full-text index"]
    Split --> Vectors["Multilingual E5 embeddings"]
    Terms --> Local[("Local PostgreSQL with pgvector")]
    Vectors --> Local
    Local -->|Dump and restore| Hosted[("Neon PostgreSQL for the demo")]
```

Discovery, fetching, extraction and chunking write inspectable files under `data/`. Each stage can be run separately. The hosted demo queries the restored index. Refreshing its sources requires an index update. See the [data model](docs/data-model.md) and [crawl scope](docs/crawl-scope.md).

### Answer a message

```mermaid
flowchart TD
    Message["Chat message"] --> Language["Detect English or German"]
    Language --> Route{"Which path?"}
    Route -->|Greeting or help| Reply["Local reply"]
    Route -->|Source search| Free["Search without Claude"]
    Route -->|Live answer| Budget{"Is live answering available?"}
    Budget -->|No| Offer["Offer source search"]
    Offer -.-> Free
    Budget -->|Yes| Rewrite["Haiku rewrites the question for retrieval"]
    Rewrite --> Hybrid["Hybrid keyword and vector retrieval"]
    Index[("PostgreSQL with pgvector")] --> Free
    Index --> Hybrid
    Free --> Links["Ranked TK links and excerpts"]
    Hybrid -->|No passages| Unknown["Insufficient evidence"]
    Hybrid -->|Passages found| Answer["Haiku drafts an answer from the passages"]
    Answer --> Check{"Citation IDs valid?"}
    Check -->|Yes| Result["Answer, clarification or insufficient evidence"]
    Check -->|No| Withhold["Withhold the answer"]
```

The live chat can use recent turns to interpret a follow-up. Source search uses vector search for English, hybrid search for German, and a small set of German insurance terms to improve matching where applicable. Citation validation checks that references point to supplied passages. Whether a passage supports a claim is assessed separately in the [answer evaluation](docs/answer-evaluation.md).

## Run locally

You’ll need Python 3.11 or newer, Git, and Docker with Compose. The commands below use a macOS or Linux shell. Indexing downloads an E5 model on first use and needs access to TK for the crawl. Free source search needs no Anthropic credentials.

### 1. Install and start the database

```bash
git clone https://github.com/mehedirahman01/insurance-bot.git
cd insurance-bot
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e ".[embeddings]"
test -f .env || cp .env.example .env
```

Edit `.env` and set a URL-safe password in both `POSTGRES_PASSWORD` and the password portion of `DATABASE_URL`. Keep the credentials and port in sync. The default local port is `5433`. If you already initialized the database, use its existing credentials.

```bash
docker compose up -d
docker compose ps
```

Wait until PostgreSQL shows `healthy`. The repository contains the pipeline and benchmark definitions. A fresh clone needs a crawl to build its local index. Choose the one-page smoke test or the full crawl below.

### 2. Build an index

<details>
<summary>One-page smoke test</summary>

On a fresh local database, this indexes only the health card page. Use it to verify the pipeline with the replacement card question.

```bash
mkdir -p data/smoke
scrapy runspider src/insurance_bot/crawl/tk_page_spider.py \
  -a url="https://www.tk.de/techniker/versicherung/tk-leistungen/versichertenkarte/gesundheitskarte-funktion-ersatz-bestellen_2105448" \
  -O data/smoke/records.jsonl
python -m insurance_bot.extract.cli --records data/smoke/records.jsonl --out data/smoke/documents.jsonl
python -m insurance_bot.chunk.cli --documents data/smoke/documents.jsonl --out data/smoke/passages.jsonl
python -m insurance_bot.index load --passages data/smoke/passages.jsonl
python -m insurance_bot.index embed --insurer tk
```

</details>

<details>
<summary>Full TK member index</summary>

```bash
mkdir -p data
scrapy runspider src/insurance_bot/crawl/tk_sitemap_spider.py \
  -a limit=100000 -O data/sitemap_urls.jsonl
python -m insurance_bot.crawl select --insurer tk
scrapy runspider src/insurance_bot/crawl/tk_fetch_spider.py \
  -a urls_file=data/discovered.jsonl -a records_file=data/records.jsonl -a limit=250
```

Repeat the fetch command until it reports no pages left for the next run. It resumes from `data/records.jsonl`. Once the crawl is complete, build the index and check coverage.

```bash
python -m insurance_bot.extract.cli
python -m insurance_bot.chunk.cli
python -m insurance_bot.index load
python -m insurance_bot.index embed --insurer tk
python -m insurance_bot.crawl status --insurer tk
```

Allow roughly an hour for the full crawl. Duration and coverage vary as TK’s site changes. Scrapy respects robots.txt and uses a download delay. See [crawl scope and coverage](docs/crawl-scope.md) for the selection rules.

</details>

### 3. Search or chat

```bash
python -m insurance_bot.web
```

Open [localhost:8000](http://localhost:8000) for free source search. Press Ctrl+C in the terminal to stop the app. You can also search the index from the terminal.

```bash
python -m insurance_bot.index search "How do I get a replacement TK insurance card?" \
  --insurer tk --mode vector
```

For live answers, install the `llm` extra and set `ANTHROPIC_API_KEY` in your local `.env`. Stop any running web process before restarting it with `--live`.

```bash
python -m pip install -e ".[llm]"
python -m insurance_bot.web --live
```

Or ask from the terminal. The example explicitly selects Haiku because the CLI’s default answer model is Opus.

```bash
python -m insurance_bot.ask "How do I get a replacement TK insurance card?" \
  --insurer tk --answer-model claude-haiku-5-5
```

The web chat has its own daily call cap (`INSURANCE_BOT_WEB_DAILY_CALLS`, default 50). The CLI and evaluations share a separate cap (`INSURANCE_BOT_DAILY_CALLS`, default 20). Both count calls. Configuration and optional settings are in [`.env.example`](.env.example). Keep `.env`, crawl output, database dumps and evaluation runs out of Git.

## Tests and evaluation

```bash
python -m pip install -e ".[test]"
python -m pytest
```

The default tests use offline fixtures and mocked Claude responses. To run the opt-in PostgreSQL tests, set `TEST_DATABASE_URL` to a test database and run `python -m pytest -m postgres`. With the embeddings extra installed, run `RUN_MODEL_TESTS=1 python -m pytest -m model` for the real E5 tests. See the [CI workflow](.github/workflows/tests.yml) for the automated checks.

- **Retrieval benchmark.** Five reviewed English/German pairs measure whether the expected passage appears in the top 1 or top 5. The no-Claude run is `python -m insurance_bot.eval.retrieval benchmarks/tk_bilingual_retrieval.json --skip-rewrite`. It needs the expected passages and fresh embeddings. Omit `--skip-rewrite` to add the paid Claude rewrite method. See the [benchmark guide](docs/retrieval-benchmark.md).
- **Answer-quality evaluation.** The rubric checks facts, qualifications, citations and brevity across 26 questions. `python -m insurance_bot.eval.answers check` checks the fixtures against the index without calling Claude. The full run makes paid calls and requires a higher daily cap. See the [evaluation guide](docs/answer-evaluation.md) for the run and review steps.
- **Notebook.** [Retrieval benchmark runs](notebooks/retrieval_benchmark_runs.ipynb) compares locally saved retrieval results. Install `.[notebooks]` and open it with `jupyter lab notebooks/retrieval_benchmark_runs.ipynb`.

## Repository guide

| Path | Purpose |
| --- | --- |
| [`src/insurance_bot/crawl/`](src/insurance_bot/crawl) | Sitemap discovery, page selection and resumable fetching |
| [`extract/`](src/insurance_bot/extract), [`chunk/`](src/insurance_bot/chunk), [`index/`](src/insurance_bot/index) | Article extraction, passage splitting, indexing and retrieval |
| [`ask/`](src/insurance_bot/ask), [`web/`](src/insurance_bot/web) | Question answering, citations and browser chat |
| [`benchmarks/`](benchmarks), [`eval/`](src/insurance_bot/eval), [`notebooks/`](notebooks) | Evaluation fixtures, commands and analysis |
| [`tests/`](tests), [`docs/`](docs), [`deploy/`](deploy) | Automated tests, project documentation and deployment scripts |

See [design decisions](docs/design-decisions.md) for implementation details, the [Cloud Run guide](docs/cloud-run.md) for the demo deployment, or the [VPS guide](docs/deployment.md) for the Compose deployment with HTTPS and a reviewer login.
