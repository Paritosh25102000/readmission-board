# Hospital Readmission Context Board

A quality and care-management operations tool built on public CMS and CDC data. It answers one question:
**which hospitals have readmission performance worse than expected, and what community context do they sit in?**

**Live demo:** [https://readmission-board.streamlit.app/](https://readmission-board.streamlit.app/)

Author: Paritosh Raikar

| | |
|---|---|
| ![Overview](docs/overview.png) | ![Drilldown](docs/drilldown.png) |
| ![Context](docs/context.png) | ![Ask the data](docs/ask.png) |

## What it answers

- **Overview**: how many hospitals have an Excess Readmission Ratio (ERR) above 1.0 for each of the six HRRP conditions, nationally and by state (choropleth plus sortable table). Every share shows the n behind it.
- **Hospital drilldown**: one hospital's profile (type, ownership, star rating, county), its county SVI against the median US county, its six HRRP condition results, and its unplanned-visit measures compared to national.
- **Context**: a scatter of hospital ERR against county SVI percentile, with Pearson and Spearman correlations, filterable by state, condition and minimum discharges.
- **Ask the data**: plain-English questions turned into SQL by an LLM (optional), or eight hand-written example questions when no key is configured (the public deployment runs this way).

ERR above 1.0 means more 30-day readmissions than expected given CMS risk adjustment. It is not the HRRP payment penalty.

## What this is not

- Not patient-facing. There is no patient-level data and no individual risk score.
- No prediction model.
- No causal claims. The SVI view is descriptive county-level context. County vulnerability is not the hospital's patient population, so reading it at patient level is an ecological fallacy.
- Not current. The data lags the present by years (see below).

## Data sources

| Dataset | Link | Reporting period (read from the files) | Grain |
|---|---|---|---|
| CMS Hospital Readmissions Reduction Program, FY2026 | https://data.cms.gov/provider-data/dataset/9n3s-kdb3 | 07/01/2021 to 06/30/2024 | hospital x condition (AMI, HF, PN, COPD, hip/knee, CABG) |
| CMS Unplanned Hospital Visits | https://data.cms.gov/provider-data/dataset/632h-zaca | varies by measure, 01/01/2022 to 06/30/2025 overall | hospital x measure |
| CMS Hospital General Information | https://data.cms.gov/provider-data/dataset/xubh-q36u | directory snapshot | hospital |
| CDC/ATSDR Social Vulnerability Index 2022 | https://www.atsdr.cdc.gov/place-health/php/svi/svi-data-documentation-download.html | ACS 2018-2022 | county |

Lag at the time of the last ingest is stored in the `data_sources` table and shown in every view (HRRP 2.4 years, SVI 3.9 years for the build in this repo). Periods in the app are read from that table, not hardcoded.

## Join method and match rate

Hospital General Information has no FIPS code, so hospitals are joined to SVI on `state abbreviation + normalized county name`. Normalization (the same on both sides): uppercase, strip accents, drop periods and apostrophes, drop the word THE, strip the suffixes County, Parish, Borough, Census Area, Municipality and City and Borough, map a leading ST/STE to SAINT/SAINTE, then remove everything that is not a letter. If two SVI counties in a state share a key, neither is matched.

**Match rate: 5,301 of 5,472 hospitals (96.9%).** The 5,472 are the 5,435 hospitals in General Information plus 37 HRRP facilities missing from it (name and state taken from the HRRP file). Unmatched hospitals stay in the data with NULL county and SVI fields. They are mostly Puerto Rico (59), Connecticut (37, SVI 2022 uses planning regions rather than the old counties), DC (11), other territories, misspelled or blank county values, and "E. BATON ROUGE" style abbreviations (15 in Louisiana). No match is guessed. Per-state counts are in the `data_quality` table.

Other data handling:

- ERR is NULL when CMS reports N/A or too few cases. This is a `suppressed` flag in the data, shown as "Too few cases", and excluded from every ERR statistic. It is never treated as zero.
- Some HRRP rows have an ERR but no published discharge count. Any minimum-discharges filter excludes them (`data_quality.hrrp_err_without_discharges`).
- SVI `-999` sentinels become NULL.
- Unplanned-visit "Compared to national" wording is normalized to Better, No different, Worse, Too few cases, Not available.

## Architecture

```
data/raw/*.csv  --scripts/download_data.py-->  (4 source files, git-ignored)
data/raw/*.csv  --scripts/ingest.py-------->   data/readmission.duckdb (committed, ~3.4 MB)
                                                tables: hospitals, hrrp, unplanned_visits, county_svi,
                                                        data_sources, data_quality; view: state_summary
app/streamlit_app.py  tabs -> overview.py, drilldown.py, context.py, ask.py
app/db.py       read-only connection, cached queries, guarded execution, grain text
app/sqlguard.py SQL validation (unit tested)
app/nl2sql.py   schema text + LLM provider
app/canned.py   eight hand-written questions
evals/          NL-to-SQL eval suite: 43 tasks, code graders, pass@k / pass^k runner (see evals/README.md)
app/theme.py    CSS and Plotly styling
tests/          pytest (guard, canned queries, eval graders)
```

Table and column descriptions are stored as DuckDB comments at ingest and reused to build the LLM schema prompt.

## Run it

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt            # requirements-dev.txt adds pytest; requirements-llm.txt adds the optional LLM SDKs
python scripts/download_data.py            # skips files that exist, --force to refresh
python scripts/ingest.py                   # builds data/readmission.duckdb
streamlit run app/streamlit_app.py
pytest
```

The committed `data/readmission.duckdb` lets you run the app without downloading anything.

## Ask the data: design and guardrails

The model receives the schema (from `information_schema` plus column comments), a short instruction set and three examples, and returns one SQL statement. It never sees row data. If the question cannot be answered from the schema (patient-level, predictive, causal) it is told to say so.

Every query, LLM-written or canned, goes through the same path:

1. `validate_sql` (`app/sqlguard.py`) tokenizes the text after removing comments and string literals, then requires a single statement starting with SELECT or WITH, rejects DDL, DML, PRAGMA, ATTACH, COPY, INSTALL, LOAD, EXPORT, CALL, SET and similar keywords, rejects file and table functions (`read_*`, `*_scan`, `glob`, `duckdb_*`, ...), file paths in FROM, and any table or view not in the database.
2. The query is wrapped as `SELECT * FROM (...) LIMIT 1000`.
3. It runs on a read-only DuckDB connection with `enable_external_access=false` and a locked configuration, with a 10 second timeout.
4. A rejection shows a clear error; the generated SQL is always displayed.

This is defense in depth for a public-data demo, not a claim of a complete sandbox. Generated SQL can still be wrong, so check the displayed SQL.

**No-key mode:** a note says the demo answers built-in example questions only, free text is disabled, and a selectbox offers eight example questions with hand-written SQL. Free text is never matched or guessed.

## LLM provider configuration

Environment variables or Streamlit secrets (both optional; see `.streamlit/secrets.toml.example`):

- `ANTHROPIC_API_KEY`: uses the Anthropic SDK. Default model `claude-sonnet-5-5`.
- else `OPENAI_API_KEY`: uses the OpenAI SDK. Default model `gpt-4o-mini`.
- `READMISSION_LLM_MODEL`: overrides the model for either provider.
- Neither: no-key mode.

Note: the LLM path has not been exercised against a live API in this repo's tests (no key was available); the guard, schema prompt builder and reply cleaning are tested.

## Deploy on Streamlit Community Cloud

1. Create a new app from repo `Paritosh25102000/readmission-board`, branch `main`.
2. Main file path: `app/streamlit_app.py`.
3. In advanced settings, choose Python 3.13.
4. No secrets are needed. `requirements.txt` is at the repo root (exact pins) and the DuckDB file is committed, so there is no download step.

The public build has no LLM key, so it answers the built-in example questions only. To use free-text questions locally, run `pip install -r requirements-llm.txt` and put `ANTHROPIC_API_KEY` (or `OPENAI_API_KEY`) in `.streamlit/secrets.toml` (git-ignored; see `.streamlit/secrets.toml.example`).

## Limitations

- Hospital-level aggregates, 2 to 4 year lag, period definitions differ between datasets and between unplanned-visit measures.
- ERR is risk-adjusted by CMS but says nothing about why a hospital differs.
- Small hospitals have noisy or suppressed ERRs; state shares with few reporting hospitals are unstable (the map has a minimum-n slider).
- County SVI is coarse: hospitals draw patients across counties, and county averages hide within-county variation.
- 3.1% of hospitals have no county context because of the join limits above.
