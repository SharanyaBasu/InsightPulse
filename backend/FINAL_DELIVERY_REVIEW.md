# Final ML/backend delivery and PR review — Task 13

Review date: November 30, 2026 (America/New_York). Source work is ready for review,
not unrestricted public production deployment. No workflow activation, secret
configuration, shared permission changes, training, servers or Git writes occurred.

## Repository state and scope

- Branch: khalil/current_market_state_inference (local, not published).
- HEAD/local main/origin-main: 5f855eb5058960434a34f28e6342c6ee65550718.
- Read-only git ls-remote confirmed actual GitHub main at that same SHA; no fetch
  or ref updates were performed. Ahead/behind: 0/0 committed changes.
- Cumulative implementation remains unstaged/uncommitted. The 25 unrelated
  planning files remain present and excluded.
- Exact proposed source inventory: 62 files (25 tracked modifications, 37 new
  files), listed below. No tracked deletions or unrelated frontend changes.

## Completed implementation

The existing 12-target Ridge v1 bundle is unchanged. Current-state construction
retains 45 state features, eight shocks, five release flags, exact 58-feature order,
12 targets and 21 trading sessions. Historical point-in-time feature/provenance
parity is independently tested. Serving reads the latest compatible validated
Supabase snapshot with the original two-session/seven-day limits; it does not
retrieve providers, retrain or silently fall back to the embedded June state.

Snapshot persistence is append-only with explicit PostgreSQL migration, RLS,
browser restrictions, payload/relational consistency checks and cutoff-first
retrieval. Source-observation metadata has its own explicit server-only migration.
Both migrations were applied/accepted in Task 6/12; Task 13 read-only checks passed.

Dashboard ingestion preserves the fixed 39 Yahoo instruments, six FRED series,
ten Finnhub symbols, five CoinGecko coins and existing calculations. Validation
precedes replacement; failures roll back, safe errors do not copy credentials,
and post-commit audit failure is not falsely reported as data rollback.

Independent workflow groups keep dashboard and scenario-state maintenance apart.
Dashboard work is component-aware/daily, with weekend crypto, trading/Fed calendars,
bounded evening retries, a daily read-only freshness check and an explicit opt-in
variable. It uses existing ingestion/state/summary paths, not restoration backups
or repeated migrations. The original daily Gemini cache is intentionally retained.
See DASHBOARD_REFRESH_HANDOFF.md for exact frequencies, age rules and limitations.

## Verification: actual versus pending

- Full feasible backend regression: 266 passed in 90.87 seconds, including 34
  dashboard worker/CLI/workflow tests and both migration configuration no-echo
  regressions. Command from backend/: `.venv/Scripts/python.exe -B -m pytest tests
  --ignore=tests/test_scenario_api.py -q -p no:cacheprovider`. The 24 Windows
  TestClient cases remain excluded locally, not declared passing.
- Focused ML suite: 39 tests passed; 225/225 historical feature and 220/220
  provenance comparisons, maximum absolute feature difference 4.97e-11.
- Original bundle smoke: 12 pipelines, 58 features, 45 state features, eight shocks,
  12 finite targets; exact-zero neutral effects, deterministic reload, matching
  explanation/confidence/warnings; reference numeric difference 4.82e-12 within
  1e-10 tolerance. Zero fitting, training-data, target-label or locked-test access.
- Both stored-freshness checks returned CURRENT with exit 0 using actual Supabase
  contents. Both migration verifiers passed. Before/after database fingerprints
  were identical; Task 13 did not repeat provider downloads, Gemini calls, schema
  application or destructive replacement.
- Task 12 dated live acceptance is supporting evidence, not rerun: all five source
  operations succeeded; seven actual ASGI requests returned 200; 72/72 unrounded
  scenario values exactly matched direct stored-state Ridge inference.
- Workflow YAML/Bash routing and isolation assertions passed. pip check found no
  broken requirements; existing dependency declarations cover the worker. No new
  dependency installation or versions were introduced by Task 13.
- Linux CI installs the trusted pinned release, runs `python -m pytest tests`
  without the local API exclusion, then runs the focused offline ML modules.
  conftest disables dotenv, sets DATABASE_URL=sqlite:// before imports, blocks
  provider sockets and supplies an isolated SQLite/frozen-clock state fixture.
  Explicit PostgreSQL acceptance helpers are not auto-collected. The local
  state-only parity cache is ignored and absent in CI, so that cache-dependent
  comparison is expected to skip there; its passing local evidence is recorded.
- Actual GitHub CI and workflow execution await publication/configuration; there
  is no current PR/check-run result to claim. Network/test safeguards are intact.
- Final git diff --check passed. All 43 protected file hashes matched the
  pre-Task-13 baseline: 14 bundle files, 25 excluded planning files and four
  original Scenario refresh files. The exact 62-file manifest matches the
  worktree; nothing is staged. A whole-file whitespace scan found only the
  unchanged pre-existing trailing space on the MarketSummary JSON declaration.

## Bounded security/deployment review

Security-best-practices guidance informed deny-by-default operational errors and
the boundaries below. User scope explicitly preserves route methods and defers
authorization/permission changes. These are deployment gates, not claimed fixes.

### SEC-1 — High: privileged GET routes need operator restrictions

- Rule: FASTAPI-AUTH-001; pre-existing behavior.
- Evidence: app.py:62 /api/market-data retrieves/persists; app.py:217
  /api/compute/daily ingests/computes; app.py:244 /api/summary/daily can ingest,
  compute and invoke Gemini. No operator dependency is present. Debug handlers
  at app.py:295 and :309 expose internal stored state/summary.
- Impact: unrestricted clients could trigger replacement/costly work or inspect
  diagnostics. Frontend visibility and CORS are not authorization.
- Required before public deployment: approved operator authentication/edge
  allowlisting, with intended cached/public reads preserved. No framework or
  public contract was changed here. Edge protection may exist outside the repo;
  it must be independently verified, not assumed absent or present.

### SEC-2 — Medium: cost/rate/concurrency controls are deployment work

- Rule: FASTAPI-LIMITS-001; pre-existing API behavior.
- Evidence: app.py:137 overview can retrieve URTH; app.py:241 summary lock is
  process-local, not a cross-worker or per-client rate limit.
- Impact: excess provider/LLM requests; overlapping manual/API refreshes are not
  serialized by the GitHub workflow concurrency group.
- Required: appropriate edge budgets/rate limits and operator coordination. Keep
  refresh-only GETs restricted; review cross-process serialization before allowing
  multiple authorized writers. Existing edge controls are not verifiable here.

### SEC-3 — High: current database credentials are overprivileged for deployment

- Rule: DB-PRIV-001 (least privilege); existing configuration, not a new grant.
- Evidence: read-only live role inspection confirmed CREATEROLE, CREATEDB and
  BYPASSRLS capabilities; app engine selection is backend/db.py:18.
- Impact: compromise of these credentials has a wider blast radius than required.
- Required: separately approved scoped API/worker/migration roles and corresponding
  server-only grants/RLS policies. Simply removing BYPASSRLS without reviewing the
  new protected-table policies would break legitimate access. No role names,
  credentials or shared permissions were changed/published by this review.

### SEC-4 — Medium: production TLS must be mandatory and verified

- Rule: DB-TLS-001; existing connection configuration.
- Evidence: the inspected client connection used TLS, but libpq sslmode was prefer;
  backend/db.py:18 delegates connection policy to DATABASE_URL.
- Impact: prefer does not require TLS or verify endpoint identity. This is not
  evidence that the observed connection was plaintext.
- Required: deployment-approved mandatory, verified TLS (for example verify-full
  with the correct endpoint/trust configuration), tested by operators. No URL,
  certificate or connection policy was modified here.

### DEP-1 — Medium: hosting and production frontend routing unverified

- Evidence: frontend/vite.config.js:8 supplies a development /api proxy only;
  MacroInputsContext.jsx:120 uses relative /api/scenario/run. No hosting manifest
  was found in this checkout. A remote public-deployment branch exists but was
  not fetched/reviewed; its existence does not prove a working deployment.
- Required before deployment: choose/verify backend hosting, install the pinned
  dependencies/trusted bundle, provide PostgreSQL config and route production
  /api traffic correctly. Prefer the existing same-origin contract; split-origin
  hosting requires an approved tight CORS policy. Never ship provider/database
  secrets in browser/VITE configuration. No deployment was performed.

### UI-1 — Delivery handoff: current-state disclosure remains frontend work

- Evidence: ScenarioPage.jsx:138–140 hardcodes historical-only wording. The UI
  principally renders increments and assumptions, not all new projection metadata.
- Required for complete frontend delivery: show actual state/cutoff/source warnings,
  baseline/scenario/incremental values, units and confidence; replace misleading
  historical-only wording with validated stored-state wording (not tick-live).
  Preserve visible 503/error handling and previous-result stale warnings. No UI
  code was changed, and no improved model accuracy/causal claim is warranted.

The snapshot migration CLI's engine initialization was moved inside its sanitized
error handler after a synthetic malformed-port reproduction showed configuration
text on stderr. Both migration CLIs now have offline no-echo regression coverage.
No additional backend correctness blocker was found after these bounded corrections.
Same-day summary caching, research confidence limits, existing API response keys,
GET methods and dashboard calculations intentionally remain unchanged.

## PR hygiene and exclusions

Candidate-file scans found no personal user paths or credential-shaped literals.
Credential-URL pattern hits are intentional synthetic sentinels in error/CLI
sanitization tests, not actual credentials. Configuration names,
GitHub secret expressions and the migration's non-secret target fingerprint are
not passwords. Private backup paths/IDs and duplicate connection fingerprints were
removed from DASHBOARD_RESTORATION_REPORT.md; the dated sanitized report belongs
in the PR. No backup data/manifests or generated provider payloads belong there.

Exclude and preserve unchanged:

- model_implementation/ (24 instruction files)
- markdown_files/MODEL_IMPLEMENTATION_PLAN.md (one original plan)
- data/scenario_playground/raw/, interim/, processed/ and other generated data
- scenario_modeling/artifacts/ (including the unchanged v1.0.0 bundle/archives)
- backend/.env, environments, caches, egg-info, node_modules and test artifacts
- the unchanged tracked backend/insightpulse.db
- all private external backups and generated acceptance receipts

No frontend files or research training notebooks/modules are changed by this PR.
Existing research files already on main are not new additions to this inventory.

## Recommended commit/PR organization (not executed)

One focused PR with three logical commits is practical:

1. Current-state construction, calendar/source handling, dependencies and ML tests.
2. Snapshot persistence/migration, stored-state Ridge API integration, strict HTTP
   validation, scenario refresh and its tests/handoff.
3. Dashboard safety/source-date migration/restoration tooling, independent refresh,
   remaining tests, CI and final handoff documentation.

app.py, init_db.py and README changes span workstreams: use reviewed hunk staging
later so each commit's imports/tests remain complete. Do not stage the full shared
file in an earlier commit if its dashboard imports are only added in the next one.
Nothing is staged now; no git add/commit/push/PR creation is authorized by Task 13.

PR title: **Add validated market-state inference and independent dashboard refresh**

Suggested PR description:

> Adds point-in-time current-state retrieval and validated Supabase persistence
> for the unchanged 12-target Ridge v1 research engine. Preserves the eight shocks,
> 58-feature schema, 21-session horizon and existing API fields; adds explicit
> snapshot provenance, projection/confidence metadata and fail-closed stale-state
> handling. Hardens dashboard replacement/error/audit behavior, explicitly migrates
> source observation dates, records genuine restoration acceptance, and supplies
> independent bounded refresh/monitor workflows. Generated data, bundles, private
> backups and 25 planning files are excluded. Migrations 001 and 002 are already
> applied/verified on the intended project; CI uses isolated SQLite and does not
> apply them. Workflows remain unactivated. Production authorization, scoped DB
> credentials/TLS, hosting/routing and frontend disclosure remain deployment/team
> follow-ups, not claims of production readiness.

Reviewer instructions: inspect migration/permissions and validation/transaction
boundaries first; run backend/ML tests offline with the trusted bundle. Do not run
manual restoration, PostgreSQL acceptance helpers or real provider commands against
shared Supabase merely to review the PR. Require Linux CI (including all 24 HTTP
tests), inspect both workflow gates/secrets/time windows, then plan activation.

## Exact proposed file manifest

```text
.github/workflows/dashboard-refresh.yml
.github/workflows/scenario-state-refresh.yml
.github/workflows/validate.yml
README.md
backend/DASHBOARD_INGESTION_SAFETY.md
backend/DASHBOARD_REFRESH_HANDOFF.md
backend/DASHBOARD_RESTORATION_REPORT.md
backend/FINAL_DELIVERY_REVIEW.md
backend/README.md
backend/app.py
backend/data_fetcher.py
backend/init_db.py
backend/llm_summary.py
backend/migrations/001_scenario_market_state_snapshots.sql
backend/migrations/002_source_observations.sql
backend/models.py
backend/providers/coingecko_provider.py
backend/providers/finnhub_provider.py
backend/providers/fred_provider.py
backend/providers/yahoo_provider.py
backend/requirements.txt
backend/ridge_scenario_engine.py
backend/schemas/scenario.py
backend/scripts/dashboard_restoration.py
backend/scripts/migrate_scenario_state.py
backend/scripts/migrate_source_observations.py
backend/scripts/refresh_dashboard.py
backend/scripts/refresh_scenario_state.py
backend/services/dashboard_errors.py
backend/services/dashboard_refresh.py
backend/services/ingestion_service.py
backend/services/ingestion_validation.py
backend/services/scenario_refresh_operations.py
backend/services/scenario_state_service.py
backend/services/scenario_state_store.py
backend/tests/conftest.py
backend/tests/postgres_dashboard_acceptance.py
backend/tests/postgres_scenario_state_acceptance.py
backend/tests/test_dashboard_error_sanitization.py
backend/tests/test_dashboard_ingestion_safety.py
backend/tests/test_dashboard_refresh.py
backend/tests/test_http_validation.py
backend/tests/test_init_db.py
backend/tests/test_observation_dates.py
backend/tests/test_scenario_api.py
backend/tests/test_scenario_refresh_operations.py
backend/tests/test_scenario_service.py
backend/tests/test_scenario_state_service.py
backend/tests/test_scenario_state_store.py
backend/tests/test_source_observations_migration.py
pyproject.toml
scenario_modeling/CURRENT_MARKET_STATE_HANDOFF.md
scenario_modeling/src/current_market_state.py
scenario_modeling/src/current_state_sources.py
scenario_modeling/src/current_state_timing.py
scenario_modeling/src/downloaders/atlanta_fed.py
scenario_modeling/src/downloaders/public.py
scenario_modeling/src/downloaders/yahoo.py
scenario_modeling/src/state_features.py
scenario_modeling/tests/test_current_market_state.py
scenario_modeling/tests/test_current_state_timing.py
scenario_modeling/tests/test_historical_state_parity.py
```

## Post-merge requirements

Follow DASHBOARD_REFRESH_HANDOFF.md for the five dashboard secrets and explicit
enable variable. Follow CURRENT_MARKET_STATE_HANDOFF.md for SCENARIO_DATABASE_URL
and FRED_API_KEY and its independent workflow. Confirm scoped credentials, TLS,
provider quotas, operator restrictions and failure notifications before activation.
Verify an approved manual check/refresh plus the first morning check; configure an
independent monitor if dropped GitHub schedules cannot be tolerated. Do not rerun
one-time migrations or private backups as routine scheduled work.

Verdict: **READY_FOR_PR_WITH_DEPLOYMENT_FOLLOWUPS**. Verification above is complete
for the feasible local scope; this is not a production-readiness assertion.
