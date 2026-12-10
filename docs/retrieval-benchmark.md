# Bilingual retrieval benchmark

**File:** `benchmarks/tk_bilingual_retrieval.json`
**Command:** `python -m insurance_bot.eval.retrieval benchmarks/tk_bilingual_retrieval.json`

## Why

English questions about German insurer pages often miss the right passage.
German full-text search can't match English words, and E5 vector search didn't rank the
"close relatives" passage in the top 5 for the English question. This benchmark measures
whether a fixed German rewrite of the question fixes that, before we build automatic
translation.

## What is compared

Every search is filtered to one insurer and keeps the top 5 results.

| Method       | Question text            | Search                              |
|--------------|--------------------------|-------------------------------------|
| `en_vector`  | original English         | E5 vector (`multilingual-e5-small`) |
| `de_keyword` | reviewed German rewrite  | PostgreSQL German full-text         |
| `de_vector`  | reviewed German rewrite  | E5 vector                           |
| `en_rewrite_de_vector` | German query written by Claude from the English question | E5 vector (same as `de_vector`) |

`en_rewrite_de_vector` tests automatic translation. Claude (default `claude-haiku-5-5`,
change with `--rewrite-model`) gets **only the English question** plus generic
instructions: keep the intent, return only the German query. It never sees the reviewed
German question, the expected passage or any search results. The report prints each
German rewrite, and the saved JSON keeps it as `query`. It needs `pip install -e ".[llm]"`
and Anthropic credentials (`ant auth login`, or `ANTHROPIC_API_KEY` in `.env`); each run
makes five small calls. Pass `--skip-rewrite` to run only the first three methods.

For each question it reports the expected passage's rank, or **MISS** with the actual top
result. The summary gives top-1 and top-5 hits per method. Results are saved under
`data/eval/` (ignored by Git).

## Rules

- **Expected passages** are identified by `heading` and `final_url`. `chunk_id` is kept
  for reference. The benchmark stores no TK passage text.
- **Review before scoring.** A benchmark with `"status": "draft"` doesn't run unless you
  pass `--allow-draft`. Set `"status": "reviewed"` once the questions and references are
  checked, and bump `version` whenever a question or reference changes.
- **Setup is checked before scoring.** The command stops if an expected passage isn't in
  the database or any passage lacks a fresh embedding, so results always cover all
  indexed passages.
- **Answer language.** The German rewrite is only used for retrieval. The chatbot must
  answer in the language the user asked in.

## Methodology

- 5 reviewed EN/DE question pairs about TK care insurance (`version` 1), each with one
  expected passage. A hit means the expected heading and URL appear in the top 5.
- All methods search the same 38 indexed passages with the same insurer filter.
- The German questions were written and reviewed by hand. The rewrite method gets only
  the English question.
- Each run is saved with a UTC timestamp and never overwritten. `notebooks/retrieval_benchmark_runs.ipynb`
  compares saved runs.

## Results so far (retrieval only, 5 questions)

| Method | Top-1 | Top-5 |
|---|---|---|
| `en_vector` | 2/5 | 3/5 |
| `de_keyword` | 3/5 | 4/5 |
| `de_vector` | 5/5 | 5/5 |
| `en_rewrite_de_vector` (Haiku) | 4/5 | 5/5 |

From runs `20261210T015748Z` (first three methods) and `20261210T021004Z` (all four; the
first three gave identical ranks). This measures retrieval only, not answer correctness
or groundedness. Five questions is too few to rank methods with confidence.

Out of scope for now: hybrid ranking and answer generation.
