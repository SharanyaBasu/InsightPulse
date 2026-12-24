> Release integration update. The workflow requires the repository variable `SCENARIO_REFRESH_ENABLED` set to `true` for both scheduled and manual runs.

# Ridge v1: serving scenarios with a refreshed market state

## Quick start

Refresh **outside** the scenario request. The ML function below produces a validated snapshot without database writes. The implemented backend command `python -m scripts.refresh_scenario_state` (from backend/) additionally appends it to Supabase. POST /api/scenario/run reads that stored state; it never falls back to June. Only a direct research-runtime call `engine.predict(shocks)` without a state still uses the embedded June demonstration snapshot.

From the repository root, use the backend virtual environment. CPython **3.14.3** matches the released bundle and verified environment; the package declares Python >=3.12. Choose **one** install command (PowerShell):

~~~powershell
# Development checkout; source changes visible without reinstalling
backend\.venv\Scripts\python.exe -m pip install -e ".[refresh]"
# OR regular installation from this revision, usable outside the checkout
backend\.venv\Scripts\python.exe -m pip install ".[refresh]"
~~~

On POSIX use the equivalent interpreter, e.g. backend/.venv/bin/python. The refresh extra adds provider clients, timezone data and exchange calendars to the pinned inference dependencies. Install it for the worker **and for a service using the public snapshot validator**. No notebooks, XGBoost or training data are required. The installed imports below are the same; use an explicit deployed bundle path outside the checkout.

Clean-install acceptance used a non-editable wheel built from this source in a temporary directory, CPython 3.14.3, and the wheel's `[refresh]` extra. From outside the checkout, the installed package constructed a synthetic snapshot and ran all 12 fitted targets using an explicit bundle path, without credentials or provider access. Run `python -m pip check` in the deployment environment too.

- **Refresh requires:** outbound HTTPS, writable system temp outside protected datasets/artifacts, and **FRED_API_KEY** for FRED/ALFRED. Inject it through the worker environment/secret manager. In a checkout the existing backend/.env is a secondary credential source; don't rely on that path in an installed package. No Yahoo, BEA or Atlanta Fed key is required. Validating or predicting from a stored snapshot needs no provider keys or network.
- **Optional:** leave **INSIGHTPULSE_STATE_TIMING_FILE** unset for automatic timing. It points to a trusted schedule JSON for tests/explicit overrides, not a file operators maintain daily. An override does not disable validation.
- **Inference requires:** obtain the trusted [Ridge v1 release](https://github.com/SharanyaBasu/InsightPulse/releases/tag/scenario-playground-ridge-v1.0.0); extract the **whole 14-file directory** at scenario_modeling/artifacts/scenario_playground_ridge/v1.0.0/ or pass its actual location. The loader checks 13 component hashes before deserializing. A joblib alone is insufficient; hashes do not make an untrusted pickle safe.

**Real refresh + inference demonstration.** Run the following from the repo root in PowerShell. It prints the actual cutoff, warnings and all 12 predictions; it makes provider requests but does not persist anything.

~~~powershell
@'
from datetime import datetime
from zoneinfo import ZoneInfo
from scenario_modeling.src.current_market_state import refresh_market_state, validate_market_state_snapshot
from scenario_modeling.src.scenario_runtime import load_scenario_model_bundle

s = refresh_market_state()
validate_market_state_snapshot(s)
engine = load_scenario_model_bundle("scenario_modeling/artifacts/scenario_playground_ridge/v1.0.0")
shocks = {
    "fed_funds_rate_change_bps": 0., "cpi_surprise_pct": 0.,
    "oil_price_change_pct": 1., "gdp_growth_surprise_pct": 0.,
    "unemployment_change_pct": 0., "pmi_change_points": 0.,
    "dxy_change_pct": 0.25, "vix_change_points": 1.,
}
r = engine.predict(shocks, current_state=s["state_features"],
                   state_sample_date=s["sample_date"], state_cutoff_date=s["state_cutoff_date"],
                   diagnostic_as_of_date=datetime.now(ZoneInfo("America/New_York")).date())
print(s["information_cutoff_at"], s["warnings"])
for name, t in r["targets"].items():
    print(name, engine.target_units[name], t["baseline_prediction"],
          t["scenario_prediction"], t["incremental_scenario_effect"])
'@ | backend\.venv\Scripts\python.exe -B -
~~~

## Public snapshot contract

| Call (scenario_modeling.src.current_market_state) | Contract |
|---|---|
| refresh_market_state(*, as_of: datetime \| None = None) -> dict[str, Any] | Synchronous. Default is now; an explicit instant must be timezone-aware and not in the future. Automatic mode targets the latest completed equity close, **not arbitrary historical replay**. Builds in isolated temporary storage, checks the selected source periods against timing evidence and validates before returning. No cached success or partial state is returned. |
| validate_market_state_snapshot(snapshot: dict[str, Any]) -> None | Check a decoded snapshot before persistence and again after reading. Returns None on success. Checks the NYSE close, timestamp order, required fields, exception evidence/warnings and arithmetic (including yield slope, CPI and real rate; absolute/relative tolerance 1e-12). This verifies structure and internal consistency, **not** independent truth of every provider observation or freshness at serving time. |
| MarketStateRefreshError | Catch this typed failure from either function. Log its controlled code, sources and cutoff (possibly absent); do not log credentials or provider payloads. Examples: TIMING_UNVERIFIED, INCOMPLETE_WINDOW, MISSING_EXPECTED_PRINT, SOURCE_INVALID_OR_UNAVAILABLE, INVALID_SNAPSHOT. |

**Wire format:** the example below is an **abridged projection** of the November 24, 2026 demonstration, not a usable snapshot or today's state. The actual object has exactly these top-level keys, **45 named finite numbers**, **14 named source records**, and the complete warning list. Persist the object returned by refresh, never reconstruct it from the illustration.

~~~json
{
  "snapshot_schema_version": "scenario-market-state-v1",
  "model_version": "scenario-playground-ridge-v1.0.0",
  "feature_schema_id": "scenario-58-feature-v1-sha256:e35317ca4566730c59d6447193901da98cb3fd2fa0a3c5d87b2a4942b2da4f61",
  "sample_date": "2026-11-24",
  "state_cutoff_date": "2026-11-24",
  "information_cutoff_at": "2026-11-24T21:00:00+00:00",
  "refreshed_at": "2026-11-26T01:16:05.944231+00:00",
  "state_features": {"cpi_yoy_pct": 3.7172508442689933},
  "sources": {
    "Yahoo:^GSPC": {
      "field": "Close", "observation_periods": ["2026-11-24"], "published_at": null,
      "eligible_at": "2026-11-24T21:00:00+00:00",
      "availability_basis": "NYSE regular close (early closes included); completed Yahoo regular-session daily bar.",
      "retrieved_at": "2026-11-26T01:15:53.491050+00:00",
      "freshness": {"status": "CURRENT_AS_OF_CUTOFF", "expected_observation_period": "2026-11-24", "age_calendar_days": 0},
      "window_start": "2025-11-21", "window_end": "2026-11-24", "usable_observations": 253
    }
  },
  "validation_status": "VALID",
  "warnings": [{"source": "Yahoo:GLD", "code": "PREVIOUS_SESSION_TERMINAL_OBSERVATION_UNAVAILABLE", "message": "Yahoo did not publish Adj Close for 2026-11-25. The entire state was rebuilt one completed equity session earlier."}]
}
~~~

Both state dates equal the selected New York session date. The information cutoff is its close, not the later retrieval/refresh time. Source records distinguish observation, publication (nullable when the exact time is unknown), eligibility, and retrieval. They carry source-specific evidence: market windows, FRED vintages, monthly initial releases, CPI calculation components or advance-GDP release evidence. Warnings have source, code and message. JSONB **does not preserve object-key order**: use the named mapping as returned. Ridge reorders by the bundle schema to assemble 8 shocks + 5 release flags + 45 states = 58 features. Never pass a positional list of JSONB values.

## Refresh timing and failures

**Suggested schedule, not an implemented scheduler:** run one independent job after the NYSE close with a vendor-publication buffer (e.g. 20:00 America/New_York on trading days). If blocked or one session behind, retry with bounded backoff later or the next morning, still using automatic timing. Use the exchange calendar for holidays/early closes, not a hard-coded 16:00 cutoff. Repeated attempts need not advance the state.

| Sources | What is considered available |
|---|---|
| Yahoo ^GSPC, ^IXIC, GLD; CL=F, DX-Y.NYB | Index closes and GLD adjusted close at a completed NYSE session, early closes included. Oil and dollar daily buckets use their exchange date envelopes and next ET midnight; they can legitimately end a date earlier. Rolling windows need 253 usable observations, with expected bars checked; no interior gap filling. |
| FRED DFEDTARL, DFEDTARU, EFFR, DGS10, DGS2, VIXCLS | Policy bounds must agree on date. EFFR is the prior Fed business day's print with next-session eligibility; H.15 rates follow bond sessions and the subsequent 16:15 ET publication rule; VIX uses the prior equity close. Both normal and fallback refreshes use dated series metadata for the selected close. If the cutoff-day archive was updated too late, verify the preceding archive instead. Recheck the metadata and require the observation response and its rows to identify that exact vintage. |
| ALFRED CPIAUCSL and UNRATE | FRED release calendar and actual initial vintage must agree. Date-only releases are usable at the next equity close. For CPI, only an **explicit missing** year-earlier index in an otherwise complete initial vintage permits YoY from exactly the previous eligible release, with its own same-vintage denominator. MoM stays on the latest release. Real-rate proxy uses the selected YoY. Record both periods and warn CPI_YOY_ONE_RELEASE_EARLIER; no substitution, zero fill or general carry-forward. |
| AtlantaFed:BEA_advance | Advance actual from Atlanta Fed workbook TrackRecord!C, not a GDPNow forecast. Corroborate the date with the BEA schedule and announcement and the initial ALFRED GDP print. Correct a quarter-end placeholder only with corroboration; warn WORKBOOK_RELEASE_DATE_CORRECTED. Eligible next equity close. |

**One-session exception:** only a single missing terminal Yahoo field confirmed as explicitly null in the daily chart, with all other source checks passing, permits rebuilding the *entire* snapshot once at the immediately preceding completed close. The attempt and reason stay in provenance; archived FRED timing and post-cutoff corporate-action guards apply. This is not permission to mix dates ad hoc. Provider outage, malformed data, a missing interior bar, unverified timing, or an invalid earlier candidate fails the refresh. On failure, keep previous valid rows; the next successful run returns the latest state it can validate.

Four distinct judgments matter: **validity** means the object satisfies its contract; **source freshness** is relative to its own publication schedule at the cutoff; **serving age** is how old that cutoff is *now*; **model confidence** describes weak historical predictive evidence and extrapolation. A valid snapshot can age out; a fresh one does not increase forecast skill. Ridge labels calendar age 0–7 days fresh, 8–30 aging and 31+ stale for diagnostics. The backend separately enforces the approved two-session AND seven-day policy below, and returns 503 rather than silently using June state.

## Implemented storage — applied and verified in Supabase

Task 6 adds `ScenarioMarketStateSnapshot` in backend/models.py and the reviewed
DDL at backend/migrations/001_scenario_market_state_snapshots.sql. This is a
separate table, not the dashboard's market_state table. PostgreSQL uses JSONB,
bigint GENERATED ALWAYS identity, timezone-aware timestamps, and checks tying
the indexed identities/dates/timestamps to the payload. SQLite unit tests use
JSON and integer IDs; they do not prove PostgreSQL protections.

From **backend/**, using the existing DATABASE_URL:

~~~powershell
# Read-only; verifies the applied schema.
.\.venv\Scripts\python.exe -B -m scripts.migrate_scenario_state --check
# Explicit apply/repeat verification. The reviewed migration is already applied.
.\.venv\Scripts\python.exe -B -m scripts.migrate_scenario_state --apply --confirm-database postgres
~~~

Use the actual configured database name for confirmation; do not put a connection
string on the command line. SQLite and unexpected schema/database configurations
are rejected. Apply creates only this table and related objects in one transaction,
then verifies them. Repeat application verifies the existing definition rather than
silently repairing an incompatible table. Check is a read-only catalog transaction.
Both modes check constraints, types, identity, descending lookup index, RLS,
trigger/function definitions and browser privileges.

The migration enables RLS with no browser policies, revokes PUBLIC/anon/authenticated
table/sequence grants and rejects UPDATE, DELETE and TRUNCATE with a statement
trigger. BYPASSRLS does not bypass the trigger. Administrative owners can disable
or remove protections; this is not tamper resistance against DB administrators.
The existing privileged backend role can insert/select; deployment with a different
non-bypass role needs separately reviewed server-only privileges/policies.

Implemented interface (launch from backend/, no provider calls):

~~~python
from db import SessionLocal
from services.scenario_state_store import append_validated_snapshot, get_latest_compatible_snapshot

# s must already be returned by refresh/validation; no network inside transaction.
with SessionLocal.begin() as db:
    snapshot_id = append_validated_snapshot(db, s)  # validates, copies, flushes; never commits itself
with SessionLocal() as db:
    row = get_latest_compatible_snapshot(db)  # ORM row or None
    snapshot = None if row is None else row.snapshot
~~~

The caller owns commit/rollback, including rolling back after a failed flush.
Reads filter exact compatibility IDs and sort cutoff DESC, refreshed_at DESC,
snapshot_id DESC. The newest compatible row is validated and its indexed metadata
compared with JSON; a malformed newest row raises SnapshotStorageError, never
silently serves an older row. Serving age is not enforced by this store.

Task 6 final acceptance (November 29, 2026): 57 focused offline backend tests
passed (21 persistence/migration tests plus 36 existing safe regressions).
PostgreSQL-specific acceptance ran in a uniquely named, empty
scenario_accept_<uuid> schema, removed afterward. It verified migration and repeat
application, JSONB round trips, identity, timezone-aware timestamps, constraints,
index/RLS/trigger definitions, UPDATE/DELETE/TRUNCATE rejection, browser denial,
rollback and concurrent out-of-order inserts with cutoff-first retrieval.
The explicit helper backend/tests/postgres_scenario_state_acceptance.py is not
automatically run by pytest; it requires an approved PostgreSQL engine and performs
mutation tests only inside its newly generated acceptance schema.

The migration was then applied transactionally to the verified InsightPulse
Supabase public schema, checked read-only and repeat-applied successfully.
At Task 6 acceptance the new table had exactly **nine** columns and **zero** rows. All eight pre-existing
application tables retained their row counts, row-content fingerprints and inspected
schema definitions. No synthetic snapshots were inserted into the public table,
and source_observations was not created. Administrative owners remain capable of
removing protections; tests do not claim otherwise. Genuine Task 7 refreshes may append rows.

Separate dashboard issue: source_observations was absent in the Task 5 live
catalog. ingest_macro_data already calls SourceObservation.__table__.create
with checkfirst before replacing macro data. With sufficient DDL permission it
can create the table itself; absence alone does not prove failure. That DDL uses
the Engine, so its transaction may commit separately from macro row writes.
On failure the preceding market-data step may already be committed and later
ingestion steps are skipped. A separately reviewed source_observations migration
(including its primary key, observed_on NOT NULL and access controls) should
replace reliance on ingestion-time DDL; it is intentionally not part of this migration.

## Implemented backend refresh and FastAPI integration

Install backend/requirements.txt **from backend/**; its editable dependency is
`-e ..[refresh]`. The existing pins are retained. Database reads and inference
need no provider credentials; the independent refresh worker needs FRED_API_KEY
and PostgreSQL DATABASE_URL. The complete trusted Ridge bundle is required by
the API, not by the refresh command.

~~~powershell
# From backend/, using its installed environment
.\.venv\Scripts\python.exe -B -m scripts.refresh_scenario_state --help
.\.venv\Scripts\python.exe -B -m scripts.refresh_scenario_state
~~~

`services.scenario_state_service.refresh_and_store()` retrieves and validates
before opening a short SessionLocal transaction. It calls the Task 6 store,
commits, then returns a JSON-safe receipt with assigned ID, cutoff, refreshed_at,
warnings, counts and a canonical JSON SHA-256. A provider, validation or database
failure produces a sanitized operational error and nonzero CLI exit, not a partial
or replacement snapshot. The command rejects SQLite and never calls dashboard ingestion.

`get_serving_state()` retrieves one compatible row, validates it, checks serving
age, and returns its payload and safe metadata. Default limits are **two completed
NYSE sessions** AND **seven elapsed days from information cutoff**, both inclusive.
Configure SCENARIO_STATE_MAX_SESSION_LAG (0–10) and SCENARIO_STATE_MAX_AGE_DAYS
(1–30) explicitly if changing policy; invalid configuration fails closed. Holidays,
early closes and intraday calls use actual completed NYSE closes. Unknown calendar
timing, a future cutoff/refresh, missing or malformed state, or either expired age
condition makes state unavailable. Age is not reset by a later refresh timestamp.

POST /api/scenario/run calls RidgeScenarioEngine, retaining the cached loader,
eight-shock mapping and release-flag behavior. It passes the stored 45 values and
both dates explicitly to predict(), with diagnostics dated in New York. No request
retrieves external provider data. StateUnavailableError becomes HTTP **503** with
string detail; bundle-loading failures have a distinct 503 message. Invalid inputs
retain **422** behavior. The endpoint is synchronous, so FastAPI runs its DB,
validation and inference work in a worker thread; no in-process scheduler was added.

Existing context, summary, regime/confidence, asset_deltas, sector_impacts and
explanation remain incremental-first. Additive fields:

- `state`: snapshot ID, compatibility identifiers, sample/cutoff dates,
  information_cutoff_at, refreshed_at, serving_age_seconds, completed_session_lag,
  latest completed session, policy limits and structured source warnings.
- `projections`: exactly 12 named targets; each contains unrounded numeric
  baseline_prediction, scenario_prediction, incremental_scenario_effect, unit,
  original target confidence, model metadata, warnings and contribution drivers.

Only these selected research fields are exposed, not the internal bundle path or
raw provider payloads. The frontend remains unchanged: old cards still work, but
displaying new metadata/Calculation Details and replacing its historical-only
copy require later frontend wiring. GET /api/scenario remains a separate dashboard snapshot.

### Scheduler-ready, not deployed

No existing production scheduler/hosting configuration was found. The repository
does have GitHub Actions, so .github/workflows/scenario-state-refresh.yml supplies
a separate default-branch cron/manual job. Under **Settings → Secrets and variables
→ Actions**, add repository secrets **SCENARIO_DATABASE_URL** (the intended
Supabase PostgreSQL connection, mapped to DATABASE_URL) and **FRED_API_KEY**.
Only the execution step receives the secrets. Missing database configuration fails
every mode; missing FRED_API_KEY fails refresh modes but not read-only monitoring.
The worker installs the refresh extra and PostgreSQL dependencies from the
repository root and runs the CLI from backend/. Do not commit secrets.

Task 10 hardens this configuration; it is still **not activated or verified in
production**. Four candidate refresh runs at **00:17, 01:17, 02:17 and 03:17 UTC,
Tuesday–Saturday**, correspond to Monday–Friday **20:17–23:17 EDT**, or
**19:17, 20:17, 21:17 and 22:17 EST**. The 19:17 EST attempt is outside the window
and performs a freshness check without provider retrieval. Holidays are determined
by the NYSE calendar, including early closes, not assumed weekdays.

Scheduled attempts may execute from **20:00 ET through, but not including, 06:00
ET the following day**, allowing delayed jobs and Friday jobs delayed to Saturday.
After that deadline they perform only a freshness check and report a missed
opportunity when appropriate. There is no unbounded retry loop. Already-current
state suppresses provider calls. Jobs share one concurrency group with
cancel-in-progress disabled and a 12-minute timeout; this serializes this workflow,
not independently launched CLI operators. Concurrent external refreshes remain
append-only and retrieval remains cutoff-first.

A separate daily **12:43 UTC** run (**08:43 EDT / 07:43 EST**, weekends included)
executes the read-only `--check-only` mode. It loads and validates the actual newest
compatible database snapshot and checks **information_cutoff_at**, elapsed age,
completed-session lag, and trading-session refresh opportunities at 20 ET. It does
not use insertion time as freshness. Weekends and holidays add no opportunities.
One missed opportunity is visible immediately and gets until 06 ET the next day
for retries. A missed deadline, two missed opportunities, or expiry triggers
attention before or when serving becomes unavailable. The API limits remain two
completed sessions and seven elapsed days; monitoring does not loosen them.

### Operational commands and outcomes

Run from `backend/` using the installed backend environment:

~~~bash
python -m scripts.refresh_scenario_state --check-only
python -m scripts.refresh_scenario_state --scheduled
python -m scripts.refresh_scenario_state
~~~

`--check-only` never calls providers or writes records and needs PostgreSQL
DATABASE_URL, not FRED_API_KEY. No flags means an explicit operator refresh outside
the scheduled window; workflow_dispatch `mode: refresh` does the same. Dispatch
`mode: check` performs only monitoring. Refreshes additionally need FRED_API_KEY.

The first output line is sanitized JSON; GitHub warning/error annotations may
follow. Status distinguishes:

| Status | Meaning |
|---|---|
| ADVANCED | Latest stored information cutoff advanced, or first valid state stored; inspect freshness too. |
| ALREADY_CURRENT | Latest eligible session already stored; no provider call. |
| SKIPPED | Non-trading session or outside the delayed-job window; freshness is still checked. |
| UNCHANGED_CUTOFF | Validated append succeeded but newest cutoff did not advance. Not an invalid-feature verdict. |
| FRESHNESS_CHECK | Read-only monitoring result. |
| FAILED | Configuration, storage, provider, validation, persistence or post-refresh verification failed. |

`freshness` reports CURRENT/BEHIND/STALE/MISSING/INVALID/UNAVAILABLE as applicable,
expected/stored cutoffs, serving availability, age, lag, missed opportunities and
retry deadline. `snapshots_at_cutoff` counts compatible stored rows at that cutoff:
repeated unchanged appends are observable, not evidence of increased freshness.

Exit **0** means no immediate intervention (an unchanged, still-valid fallback
inside its grace period emits a warning). Exit **1** means an operational failure.
Exit **2** means freshness needs attention, including missing/expired state or a
missed deadline. A valid fallback can therefore have exit 2 for lack of progress
without being rejected as mathematically invalid. Nonzero exits fail the Actions
job; fixed annotations contain no raw exception messages or connection strings.

### Recovery and activation

- Temporary provider failure: retain prior snapshots and let the next bounded
  attempt retry; run the explicit operator command after the provider recovers.
- Unchanged cutoff: inspect the receipt's dates, age, missed count and repeated-row
  count. Do not use refreshed_at as evidence of recovery. Retry the existing
  validated refresh; never synthesize source values or relax freshness limits.
- Delayed job: recover until 06 ET. Later jobs check and alert rather than silently
  succeeding with stale state; use manual dispatch/CLI if retrieval is needed.
- Multiple missed runs or expired state: repair the cause, execute the normal
  refresh, then run `--check-only` and verify an adequately advanced stored cutoff.
  It reconstructs the latest eligible state, not every missed historical session.
  Serving stays 503 until a compatible sufficiently recent state is present.
- Missing/invalid credentials: fix SCENARIO_DATABASE_URL/FRED_API_KEY in Actions
  (or local DATABASE_URL/FRED_API_KEY); rerun. Do not paste credentials into logs.
- Invalid stored state: inspect compatibility and validation diagnostics under
  approved operator access; no silent older-row or embedded-June fallback exists.

After merge, enable/check Actions schedules and failure notifications, configure
the intended secrets, run manual `check` and `refresh`, and verify the first timed
refresh plus next morning check against the database. None of those activation
steps was performed by Task 10. A workflow cannot alert if GitHub drops **every**
scheduled execution or disables scheduling. For a production availability promise,
use an independently operated dead-man/freshness monitor (not configured here).
GitHub delays, provider formats and external availability remain limitations.

Task 10 offline acceptance: **150 backend tests passed**, including **37 new
operational tests**, with the existing 24 Windows-blocked TestClient tests excluded.
Workflow YAML parsing, Bash syntax/mode-routing checks and installed dependency
pins passed; `pip check` found no broken requirements. The **39 focused ML tests**
and offline Ridge bundle smoke test passed. All 14 original artifact files and 25
excluded planning files remained unchanged. No live refresh, shared database
access, secrets configuration or deployment was performed for this acceptance.

The runtime derives five flags from event shocks unless all flags are supplied. It holds flags and state identical within each pair. Ridge is additive: changing state can move both predictions; subtracting cancels the shared state, so the same shocks and flags give the same incremental effect up to floating-point error. A zero increment is **not** a flat baseline. All quantities cover **21 trading sessions**, are experimental predictive associations, not causal effects or production forecasts.

### Task 7 dated backend acceptance

On November 29, 2026 the actual backend CLI committed genuine snapshot **1** with
sample date 2026-11-27, information cutoff **2026-11-27T18:00:00Z** (13:00 ET early
close), refreshed_at **2026-11-29T23:20:24.367522Z**, 45 finite features and 14 sources.
Persisted canonical JSON matched the refresh receipt SHA-256
`86514af4a8c1b3bd63b4b1c5d88f03650db2373154bdf19b8a6cd299598d8ece`.
CPI_YOY_ONE_RELEASE_EARLIER and WORKBOOK_RELEASE_DATE_CORRECTED warnings remained
visible. No manual timing file, synthetic input or dashboard ingestion was used.

The actual backend service selected row 1 for neutral and oil +1%, DXY +0.25%,
VIX +1-point scenarios. All 12 outputs were finite; all neutral increments were
exactly zero; every unrounded projection agreed exactly with direct Ridge using
the same stored state (maximum absolute difference 0). Provider functions were
blocked during inference and called zero times. At verification, age was
192161.028047 seconds, session lag 0: within the approved policy. All eight
unrelated table contents and inspected schema fingerprints remained unchanged.

Offline verification: **98 non-HTTP backend tests** passed and **39 ML tests**
passed, including 225/225 feature and 220/220 provenance comparisons. The 24 HTTP
tests remain collected for Linux CI; the Windows TestClient attempt stopped at
setup because the intact network guard blocks asyncio's loopback socketpair.
No server or real HTTP acceptance was performed; those are Task 8.

## Verification and limitations

Run from a checkout with the refresh extra (offline; the five-case parity test needs the separate state-only research cache and skips if unavailable):

~~~powershell
backend\.venv\Scripts\python.exe -B -m unittest scenario_modeling.tests.test_current_market_state scenario_modeling.tests.test_current_state_timing scenario_modeling.tests.test_historical_state_parity scenario_modeling.tests.test_state_features.StateFeatureUnitTests
~~~

**39 focused tests** with the cache and trusted bundle present, including regressions for dated archives, GDP year rollover, stored-snapshot validation, Yahoo evidence and recovery. Five historical cases: 225/225 feature values within tolerance (max absolute difference 4.97e-11); 220/220 provenance fields matched. All 13 original bundle component hashes matched. The quick-start command is the separate **real-provider** demonstration; its cutoff and values will change. No training, final-test targets or frozen data writes are involved.

On November 28, 2026 (New York), the corrected refresh validated the November 27 early close at **13:00 ET** directly, with 14 sources and 45 features. GDP correction and CPI age warnings applied; no previous-session warning applied. All 12 targets were finite, neutral increments were exactly zero and the largest cross-state increment difference was 3.56e-15 or less.

**Dated acceptance evidence, not a live forecast:** the November 25, 2026 evening attempt found GLD's terminal adjusted close explicitly null. The November 24 16:00 ET snapshot passed strict JSON round-trip validation with 45/45 finite values and 14/14 sources. October CPI MoM used its November 10 vintage; YoY used September's October 14 vintage because the October 2025 denominator was missing. GDP's advance date was independently corroborated. For the quick-start shocks (all release flags zero), the recorded refreshed results were:

| Target (percent except yield in bp) | Baseline | Total scenario | Increment |
|---|---:|---:|---:|
| sp500 | 1.163157 | 1.149506 | -0.013651 |
| nasdaq | 1.343170 | 1.328188 | -0.014981 |
| ten_year_yield_bps | 0.458605 | 0.459454 | +0.000850 |
| dxy | -0.586450 | -0.431974 | +0.154476 |
| gold | 12.642376 | 12.520860 | -0.121516 |
| oil | 1.066261 | 1.066758 | +0.000496 |
| technology | 1.818994 | 1.818830 | -0.000163 |
| energy | 1.399467 | 1.390071 | -0.009396 |
| financials | 0.868914 | 0.867687 | -0.001227 |
| utilities | 3.216995 | 3.137383 | -0.079612 |
| healthcare | 1.073410 | 1.072363 | -0.001047 |
| consumer_discretionary | 1.228159 | 1.211925 | -0.016234 |

Compared with the embedded June state, baseline and total changed for **12/12**; maximum absolute change in increment was **2.22e-16**. Neutral increments were exactly zero. Four gold inputs exceeded training ranges (21-session return, 252-session drawdown, and distances to 50-/200-session averages). S&P 500, energy and consumer discretionary had low research confidence with warnings; the other nine had very low confidence. The large gold baseline is an extrapolation warning, not evidence of better forecasting.

Maintain calendar pins and monitor provider formats, revisions, rate limits, and outages. Retrieved adjusted prices are not a complete historical point-in-time archive; archive/vintage and corporate-action checks are safeguards, not guarantees of arbitrary replay. If neither eligible close validates, there is no new snapshot. Operators must enable/monitor the scheduler-ready workflow and configure secrets; frontend metadata wiring and actual HTTP acceptance remain later work. The database migration and backend integration are implemented. No deployed scheduler, improved forecast accuracy or change to Ridge v1 is claimed.
