# Task 12: Dashboard schema and live restoration acceptance

Completed November 29, 2026, America/New_York. Quote/metric timestamps below are
UTC (November 30 UTC is still November 29 locally). This is dated acceptance,
not a promise that stored observations remain current without future refreshes.

## Target, baseline and backup

The connection matched the independently established InsightPulse target fingerprint.
PostgreSQL authentication, public schema and all eight existing dashboard models
were verified. No credentials or complete connection strings were displayed.

Before writes, eight dashboard tables (13,957 original rows, 2,436,307 payload
bytes) were exported into a fresh private directory outside Git, with JSONL rows,
schema/data fingerprints, file sizes and verified SHA-256 checksums. Private backup
locations and identifiers are deliberately omitted from this public handoff.
Access is restricted to the operator and system account. Keep it private;
legacy ingestion logs may contain sensitive old error text. The backup and generated
acceptance receipts are deliberately not repository files.

## Migration and PostgreSQL acceptance

`002_source_observations.sql` creates exactly one table:

| Column | PostgreSQL type | Constraint |
|---|---|---|
| metric | varchar | primary key, not null |
| observed_on | date | not null |

The primary key supplies the required index; the existing all-row overview lookup
does not need an additional index. RLS is enabled, with no browser policies and
no PUBLIC/anon/authenticated table privileges. Existing backend owner/BYPASSRLS
access works; no global roles or unrelated table permissions were changed.

The runner verifies the target fingerprint, database/schema, exact model columns,
types/nullability/defaults, constraints, indexes, RLS and browser privileges. It
uses a transaction, bounded locks and an advisory transaction lock. Existing
incompatible tables are rejected, not silently altered. Compatible repeat
application only verifies the existing table.

Acceptance ran in a new `dashboard_accept_<uuid>` schema, which was removed in
finally and confirmed absent. Verified migration/repeat/check, actual source-date
and market/macro persistence, overview queries, failed-replacement rollback of
both records and source metadata, and browser-role denial. No synthetic records
were inserted into application tables.

The reviewed migration was then applied to public. Post-check and repeat application
passed; the new table initially had zero rows. All nine pre-existing application
table schema/data fingerprints were unchanged immediately after migration.

Ordinary macro ingestion no longer issues DDL. PostgreSQL bootstrap excludes
source_observations (and the scenario snapshot table); SQLite legacy initialization
still creates its source-date table. Explicit migrations own PostgreSQL security.

## Genuine provider results and persisted counts

Each existing ingestion operation ran once, using its genuine provider. No source
substitution or validation relaxation was used.

| Table | Rows before | Rows after | Latest before | Latest after |
|---|---:|---:|---|---|
| market_data | 250 | 250 | 2026-07-15 | 2026-11-27 |
| macro_data | 13,248 | 13,344 | 2026-07-15 | 2026-11-25 |
| equity_quotes | 70 | 80 | 2026-07-17 03:21:20 UTC | 2026-11-30 04:46:23 UTC |
| crypto_quotes | 40 | 45 | 2026-07-17 03:21:19 UTC | 2026-11-30 04:46:28 UTC |
| calculated_metrics | 260 | 312 | 2026-07-17 03:21:19 UTC | 2026-11-30 04:46:28 UTC |
| ingestion_runs | 47 | 52 | 2026-07-17 | 2026-11-30 UTC |
| market_state | 21 | 22 | 2026-09-19 | 2026-11-29 |
| market_summary | 21 | 22 | 2026-09-19 | 2026-11-29 |
| source_observations | absent | 6 | — | 2026-11-25 |
| scenario_market_state_snapshots | 1 | 1 | 2026-11-27 18:00 UTC | unchanged |

- Yahoo: 250 unique aligned dates, December 1, 2025–November 27, 2026; all 39
  required instrument fields finite. Existing one-year window, Close fields and
  common-date alignment retained.
- FRED: 13,344 complete rows, June 1, 1976–November 25, 2026; all six required
  fields finite. Existing mixed-frequency forward filling retained.
- Finnhub: ten new finite-price quotes for AAPL, AMZN, DIA, GOOGL, META, MSFT,
  NVDA, QQQ, SPY and TSLA. Intentionally nullable fields remain supported.
- CoinGecko: five new finite-price quotes for BNB, BTC, ETH, SOL and XRP. The
  response must cover the existing requested five coin IDs; no partial response
  is accepted as complete. New quote rows require a usable price; optional
  volume/other fields are not made mandatory.
- Calculations: 52 new distinct metric names, all finite, using unchanged
  definitions and the restored inputs. Existing calculated-history rows retained.
- Logging: five success records, with rows_written 250, 13,344, 10, 5 and 52;
  all new error_message fields null. No live operation failed. Failure preservation
  was separately tested offline and in PostgreSQL acceptance.

Quote timestamps are retrieval/snapshot times under the existing UTC-naive
contract, not guaranteed exchange trade timestamps. Sunday retrieval does not
mean US equities traded Sunday. No timestamp convention was changed.

## Original FRED observation dates

Persisted metadata exactly matched the provider attributes captured before fill:

| Metric | Observation period |
|---|---|
| CPI | 2026-10-01 |
| Unemployment | 2026-10-01 |
| Fed_Funds_Rate (monthly FEDFUNDS) | 2026-10-01 |
| GDP | 2026-07-01 |
| DGS2 | 2026-11-25 |
| DGS10 | 2026-11-25 |

These are observation periods, not publication dates or refresh times. The
dashboard's revised FRED values/calculations are not the Scenario Playground's
separate point-in-time ALFRED feature construction.

## Market state, summary and API acceptance

The data fetcher does not populate market_state or market_summary. The existing
`compute_daily(skip_ingestion=True)` operation separately persisted the November
29 state with 18 evidence items. The existing configured Gemini summary operation
then used that stored state with refresh_data=false; provider ingestion was not
repeated. The summary passed deterministic validation (zero issues) and existing
semantic verification: validation.status=verified. Its data_as_of spans November
25–30 in stored UTC evidence dates; generation date is distinct from observation
dates. Model verification is a guardrail, not a guarantee of financial accuracy.

The execution reviewer initially blocked Gemini transmission. After inspection
confirmed only public-provider calculated market metrics/classifications, with no
credentials, URLs, account holdings, personal data or user scenarios, the narrowed
existing-provider request was approved. No alternate provider or indirect bypass
was used.

Actual in-process ASGI requests against stored Supabase data returned HTTP 200:

- GET /api/history: 250 records.
- GET /api/macro: 13,344 records.
- GET /api/overview: nine market cards, ten sectors, correct original macro
  dates and the existing optional URTH cross-asset quote.
- GET /api/scenario: existing daily dashboard contract.
- GET /api/summary/daily: cached verified summary; regeneration blocked during
  this read test.
- POST /api/scenario/run: neutral and nonzero scenarios, each with all 12 finite
  projections, correct units, confidence and warnings. Neutral increments exactly
  zero; 72/72 unrounded values exactly matched direct stored-state Ridge inference.

No servers were started. Verification requests did not modify database contents.
One existing optional URTH overview retrieval was needed, not a repeated 39-ticker
download. Original records in all six append/history tables were compared by ID
against the private backup and remained unchanged. Only the intended market/macro
replacements, new metadata, quote/metric/run appends and new state/summary occurred.

## Scenario/model preservation and regression

Scenario snapshot 1 retains cutoff 2026-11-27T18:00:00Z. Its data fingerprint
`06ba49b7c5f2bc40b18f348388f172f9` and schema fingerprint remained unchanged.
No scenario refresh ran, and the 58-feature/12-target/21-session contract was not
changed. Ridge v1.0.0 was neither retrained nor regenerated.

230 backend tests passed (the existing 24 Windows-blocked TestClient tests remain
for Linux CI). The 39 focused ML tests passed: 225/225 historical feature and
220/220 provenance comparisons. PostgreSQL acceptance passed independently.
Original bundle smoke/integrity and git diff --check passed. All 14 bundle files,
25 excluded planning files and four protected scenario-refresh files retained
their SHA-256 hashes. Smoke verification reported 12 pipelines, 58 features,
finite outputs, exact-zero neutral increments, deterministic reload and matching
confidence/explanation/warning references, with zero fitting, training-data reads,
target-label reads or locked-final-test accesses.

## Regular refresh readiness and remaining work

Controlled manual restoration and existing API reads are working. Repository
inspection at Task 12 found no automatic dashboard ingestion scheduler; the existing
scenario-state workflow was separate and unchanged. Task 13 subsequently added
scheduler-ready dashboard automation; see DASHBOARD_REFRESH_HANDOFF.md. Neither
workflow has been activated by these implementation tasks.

Smallest proposed follow-up: a separate GitHub Actions dashboard workflow with
its own concurrency group, trusted-default-branch restriction, bounded daily
evening New York schedule/retries, existing provider secrets and sanitized
per-operation receipts. Avoid redundant closed-session market retrieval, retain
weekend crypto refresh where required, and compute state/summary from successful
stored inputs without repeating all provider calls. Monitor original observation
dates, accurate run status and failed/nonadvancing refreshes. It must not depend
on the Scenario Playground refresh job succeeding. No new scheduling platform is
needed. This proposal is not implemented or deployed here.

Before unrestricted public deployment, resolve the operator-authorization and
rate-limit requirements in DASHBOARD_INGESTION_SAFETY.md and verify Linux CI.
Provider outages, revisions and rate limits remain external risks; current
successful retrieval is not a future availability guarantee.

## Task 12 repository changes

Added:

- backend/migrations/002_source_observations.sql
- backend/scripts/migrate_source_observations.py
- backend/scripts/dashboard_restoration.py
- backend/tests/postgres_dashboard_acceptance.py
- backend/tests/test_source_observations_migration.py
- backend/DASHBOARD_RESTORATION_REPORT.md

Modified:

- README.md
- backend/README.md
- backend/DASHBOARD_INGESTION_SAFETY.md
- backend/init_db.py
- backend/services/ingestion_service.py
- backend/providers/coingecko_provider.py
- backend/tests/test_init_db.py
- backend/tests/test_observation_dates.py

No frontend changes, dependency installation, model/feature changes, scenario
scheduling changes, servers, staging, commits, pushes or PR operations occurred.

Final verdict: **TASK_12_COMPLETE**. This verifies controlled restoration and
manual operation, not deployment or an activated dashboard scheduler.
