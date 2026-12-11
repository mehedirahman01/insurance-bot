# Answer-quality evaluation

**Cases:** `benchmarks/tk_answer_quality.json`
**Command:** `python -m insurance_bot.eval.answers`

The [retrieval benchmark](retrieval-benchmark.md) asks whether the right passage was found.
This evaluation asks whether the *answer* is right.

## What is tested

20 cases, 26 questions. Eight cases are the long-term care regression set. The others cover costs,
eligibility, reimbursements and how to get something done, and include conditional answers, a question
that needs clarification and one the index cannot answer. Two old "cannot answer" cases
(`care-allowance-amount`, `dental-cleaning`) became answerable when the index grew, so their
expectations changed.

Each answerable case lists expected facts, qualifications, and the passages that must reach the model,
by `chunk_id` and `content_hash`. A list inside `support` means any one of them is enough. Facts are
paraphrased and no TK text is stored.

Questions run through `make_ask`, the same function the `ask` command uses, with
automatic language detection. The pipeline receives only the question, so expected facts
and passage IDs cannot reach a model. A test checks this.

## How to run it

```bash
python -m insurance_bot.eval.answers check     # free: cases vs. the index, flagged ambiguities
python -m insurance_bot.eval.answers run       # paid: 26 answers and 26 query rewrites
# fill in the ...-review.json file it names, then:
python -m insurance_bot.eval.answers report data/eval/answers/<run>.json
```

`run` stops before any paid call if a supporting passage is missing or changed. Each run
gets its own timestamped files in `data/eval/answers/` (ignored by Git): the answers, a
review file where every score is `null`, and, after `report`, a Markdown table. A failed
question is saved with its error and stays `unscored`. Answers vary between runs, so score
each run separately.

## What is reported

| Column | How it is scored |
|---|---|
| passage reached model | automatic: every required passage was retrieved |
| facts, qualifications, wrong claims | manual |
| citations supported | manual |
| language | automatic, from the text Claude wrote; set `language_correct` if it says `unscored` |
| words, concise | automatic word count; manual: is it as short as the question allows? |
| outcome as expected | automatic: answered, needs clarification or insufficient evidence |

## Manual review rubric

Read each answer next to its saved passages, then fill in:

- **`facts`, `qualifications`**: `true` if the answer states it, in any wording. `false` if
  it is missing, vague or wrong.
- **`wrong_claims`**: list each claim that contradicts the passages or misstates what they
  say, including in `unresolved`. Use `[]` if there are none.
- **`citations`**: one score per statement. Use only the passages that statement cites.
  - `full`: they support all of it.
  - `partial`: they support some of it.
  - `none`: they do not support it. A valid citation ID alone earns nothing.
- **`concise`**: `false` if it contains something the question did not need.
- **`notes`**: anything worth remembering, such as irrelevant background.

Leave anything you could not judge as `null`.

## Results: TK member pages (2026-12-11)

Scored by Claude, not yet checked by a person.

**How the numbers came about.** The set was run four times, because the first runs exposed search
and prompt problems that were then fixed. The last run stopped after 17 questions when the API credit
ran out. Of the 26 scored answers, 17 are from that run, 4 are from a spot check of the same code, and
5 (`lost-card` in both languages, `family-insurance-minijob`, `child-sick-days`, `laser-eye-surgery`)
are from the run before the last search fix. The questions were also used for tuning, so expect
somewhat lower scores on new ones.

| Measure | Result |
|---|---|
| **Retrieval:** required passages reached the model | 24/25 |
| **Correctness:** questions with all expected facts | 24/25 |
| Questions with all important conditions | 21/21 |
| Wrong claims | 0 |
| **Groundedness:** statements fully supported by their citations | 73/77 |
| **Concise:** as short as the question allows | 13/26 |
| Correct answer language | 26/26 |
| Outcome as expected (answer, clarification, insufficient) | 26/26 |

Retrieval by method, same 25 questions and saved queries, 12 passages: keyword 19, vector 23, hybrid 23,
hybrid plus the rest of well-matching pages 24.

Weak spots:

- **Length.** Half of the answers add a sentence the question did not need. Median: 72 words.
- **Missed passage.** For the travel vaccination, "pay first, then get reimbursed" is on a page about
  vaccination advice that the search does not find.
- **Loose wording in 4 statements.** For example, `respite-care-de` says half the care allowance
  continues, but that is only for full days.

### What the first runs exposed

| Problem | Fix |
|---|---|
| Sick pay was once "insufficient evidence": the insurer's name in the query matched TK's join-us page | Insurer name removed from queries |
| `sick-pay` lacked the maximum duration, `respite-care` used outdated amounts | Remaining sections of a well-matching page are read |
| The query writer changed "Zahnspange?" to "for children" | German questions are searched as typed; output has a fixed format |

## Earlier result: five long-term care pages

Run `20261211T012426Z` on 15 questions and 38 passages: every required passage and fact, no wrong
claims, 46 of 47 statements fully supported.
