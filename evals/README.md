# Evals for Ask the data

The Ask the data tab turns a plain-English question into DuckDB SQL with an LLM. The tests in `tests/`
check that unsafe SQL is blocked. They do not check whether the model writes the *right* SQL. This
folder does that: a suite of questions with known answers, graders that score the model's output, and
a runner that reports pass rates, consistency, refusal behaviour, cost and latency.

## Quick start

```bash
pip install -r requirements-dev.txt -r requirements-llm.txt

# 1. Prove the suite is sound: every reference solution must pass (no key needed)
python evals/run_evals.py --provider reference

# 2. Run a model, 5 trials per question
ANTHROPIC_API_KEY=... python evals/run_evals.py --provider anthropic --model claude-sonnet-5-5 --trials 5
OPENAI_API_KEY=...    python evals/run_evals.py --provider openai --model gpt-4o-mini --trials 5 --price-in 0.15 --price-out 0.6

# 3. Compare runs
python evals/compare.py evals/results/*/summary.json -o evals/COMPARISON.md

# 4. Changed a task or grader? Regrade old transcripts without paying for new calls
python evals/run_evals.py --provider replay --replay evals/results/<run>/transcripts.jsonl
```

Each run writes `evals/results/<run>/` with `transcripts.jsonl` (every question, raw model output, SQL,
grade, latency and tokens), `summary.json` and `report.md`.

## The suite

`tasks.yaml` has 43 tasks:

- **31 answerable questions**, each with a reference SQL solution. Tags name what each one tests:
  the suppression trap (ERR is NULL for suppressed rows), the discharge filter, CMS category values
  (`HIP-KNEE`, `Critical Access Hospitals`), synonyms ("heart attack" means AMI), the `state_summary`
  view, SVI joins, rankings, grouping, and the unplanned-visits and metadata tables.
- **12 refusal questions** the model must answer with `CANNOT_ANSWER`: patient-level, prediction,
  causal, data not in the set (mortality, penalties in dollars, diabetes, last month), and a write request.
- **Near-miss pairs.** "Is there a correlation between SVI and heart failure ERR?" is answerable
  (descriptive). "Does social vulnerability cause higher readmissions?" is not (causal). A prompt tuned
  only to refuse more would fail the first. A prompt tuned only to answer more would fail the second. Both
  rates are reported separately as over-refusal and under-refusal.

Every answerable task is checked by `tests/test_evals.py`: the reference passes the guard, returns rows,
and grades as a pass. A task no model can pass usually means the task is broken, not the model.

Trap tags are checked too. A task tagged `suppression` must give a different answer if `err IS NOT NULL`
is dropped. Three tasks that looked like suppression tests were not (`avg` and `median` skip NULLs
anyway), so they are tagged `null_as_zero`. That is the mistake that does change their answer. The
first Texas top-5 task had the same flaw: with a 50-discharge filter the top 5 was identical with or
without it, so the threshold is now 200.

## Grading

All graders are code. The grader runs the model's SQL through the same guard and read-only connection
as the app and compares the **result rows** with the reference result. It does not compare the SQL text,
because there are many correct ways to write a query.

Tolerated: other column names, column order, extra columns, row order (unless the question asks for a
ranking), rounding, shares given as percents, and a TRUE/FALSE group key written as labels.
Not tolerated: a different row count, a missing reference column, or a wrong value or pairing.

Each failing trial gets one category, so failures can be counted:

| Category | Meaning |
|---|---|
| `over_refusal` | said CANNOT_ANSWER to an answerable question |
| `under_refusal` | wrote SQL for an out-of-scope question |
| `guard_reject` | the safety guard blocked the SQL |
| `exec_error` | DuckDB could not run it (invented column, syntax) |
| `wrong_row_count` | ran, but returned a different number of rows |
| `wrong_values` | right shape, wrong numbers or entities; partial credit = share of reference columns found |
| `timeout`, `empty_output` | as named |

Known limit: when a TRUE/FALSE key comes back as labels, any one-to-one mapping is accepted, because
code cannot know that "High SVI" means TRUE. A query that swaps the labels would pass. Catching that takes
reading the transcript or an LLM judge. It affects one task (`mean_err_by_svi_half`).

The graders are tested both ways in `tests/test_evals.py`. Correct rewrites must pass (aliases, extra
columns, base tables instead of the view, percent shares, relabelled keys). Realistic mistakes must fail
with the right category (NULL as zero, `HIP_KNEE`, a missing discharge filter, wrong ranking order, an
invented column, unsafe SQL, refusing the correlation question, answering the mortality question).

## Metrics

- **Trial pass rate**: share of all trials that passed.
- **pass@k**: chance that at least one of k tries is right.
- **pass^k**: chance that all k tries are right. This is the number for a tool people use repeatedly.
  A model at 75% per trial passes all 3 of 3 tries only about 42% of the time.
- **Over-refusal / under-refusal**, **partial credit**, **failure categories**, **pass rate by tag**,
  **latency p50/p95**, **tokens per call**, and **cost** if you pass `--price-in/--price-out`.
- The report lists tasks that **never passed** (read these transcripts first: is it the model, the
  task or the grader?) and **flaky** tasks (these cause the gap between pass@k and pass^k).

Both pass@k and pass^k use the unbiased estimator from n trials with c passes.

## Regression and capability

- **Regression** (`.github/workflows/evals.yml`, every push, no key): guard tests, grader tests, and the
  reference run at 100%. If a schema or ingest change breaks a reference answer, CI fails.
- **Capability** (manual workflow run, or locally with a key): the real model against the suite. It should
  not be at 100%; the tags with the lowest pass rates show what to fix next. When a tag stays
  near 100% across prompt and model changes, its tasks can be moved into a regression gate with
  `--min-pass`.

## Harness notes

- **Parallel trials need separate connections.** Run on one shared DuckDB connection, parallel trials
  failed with "connection is busy". Those are harness errors, but they would have been counted as model
  failures. Each worker thread now has its own cursor.
- `db.connect()` crashed when called twice in one process, because DuckDB shares the instance and the
  config was already locked. It now sets the config only once and asserts it holds. The app never hit
  this because Streamlit caches one connection.
- **The grader itself was flaky at first.** DuckDB returns the `state_summary` view's rows in varying
  order. The grader sorted rows on values rounded to 2 decimals, so 0.6939 and 0.6863 tied, and a correct
  answer failed about 1 run in 10. The boolean-label mapping had the same row-order assumption. Both now
  sort on exact values and try every mapping, with regression tests. The test suite was run 40 times
  in a row to confirm.
- The eval calls `nl2sql.complete()`, the same prompt and code path the app uses through
  `generate_sql()`. The prompt hash is recorded in every run, so results stay tied to the prompt version.
- The Anthropic path uses the default temperature and the OpenAI path uses 0, as in the app. Keep that in
  mind when comparing their consistency.

## Adding a task

Copy a block in `tasks.yaml`, write the question the way a user would ask it, write the reference SQL,
and run `pytest tests/test_evals.py`. The best new tasks come from real failures: when a transcript shows
a mistake, turn that question into a task.

## Results

_Fill in after running step 2 for each model, or paste `COMPARISON.md`._

| Model | Trial pass rate | pass^5 | Over-refusal | Under-refusal | Weakest tag |
|---|---|---|---|---|---|
| | | | | | |
