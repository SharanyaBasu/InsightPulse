# Developing InsightPulse

[README](../README.md) · [Release guide](../RELEASE.md) · [Scenario contract](#scenario-contract) · [Validation](#validation)

## Choose a local setup

**For a complete demo**, follow [Run locally](../README.md#run-locally). The preview reads the dashboard archive using `git show HEAD:backend/insightpulse.db`, so use a Git clone. It starts both the compiled frontend and API on port 8139. A temporary database contains a validated July 3, 2024 fixture. The inference clock is fixed to July 4. Stopping the process cleans up the temporary database. Browser storage persists independently.

**On Windows**, use `py -3.13 -m venv .venv` and activate with `.\.venv\Scripts\Activate.ps1` in PowerShell or `source .venv/Scripts/activate` in Git Bash. Run each parenthesized command from the README inside its indicated directory, returning to the repository root between steps. In PowerShell use `Copy-Item` for file copies.

**For development with hot reload**, install the Python requirements and bundle as in the README. Use a dedicated development database. The following commands assume macOS, Linux or Git Bash with the root virtual environment active. Only copy the template if you need a new local configuration. Review the database destination before initializing anything.

```bash
cd backend
test -f .env || cp .env.example .env
# Review .env and any inherited DATABASE_URL before continuing.
python init_db.py
python -m uvicorn app:app --host 127.0.0.1 --port 8000 --reload
```

In a second terminal from the repository root, run the frontend.

```bash
cd frontend
npm ci
npm run dev
```

Open [Vite](http://127.0.0.1:5173/) or the [development API explorer](http://127.0.0.1:8000/docs). An empty database will have no dashboard observations. The normal server also requires an independently populated scenario snapshot. If you only need to inspect results, the disposable preview provides both datasets.

## Database and refresh setup

`init_db.py` creates legacy tables. It excludes scenario snapshots everywhere and also excludes source observations, refresh jobs and leases on PostgreSQL. For an independent PostgreSQL installation, review the migrations against the intended database and confirm backups first. Run these inspections from `backend/`.

```bash
python -m scripts.migrate_scenario_state --check
python -m scripts.migrate_source_observations --check
```

- [001](../backend/migrations/001_scenario_market_state_snapshots.sql) protects the append-only scenario state. Review the [state handoff](../scenario_modeling/CURRENT_MARKET_STATE_HANDOFF.md) before using the scenario migration runner with `--apply`.
- [002](../backend/migrations/002_source_observations.sql) keeps actual observation dates for macro series. Follow the [restoration report](../backend/DASHBOARD_RESTORATION_REPORT.md) for the reviewed procedure.
- [003](../backend/migrations/003_refresh_jobs.sql) adds refresh jobs and leases. Check the tables are absent before applying the migration once as the migration owner.

Provision separate database permissions for reads, dashboard writes and scenario appends. Review grants, sequence permissions and row policies. Keep credentials outside source control. The [scheduled updates guide](../RELEASE.md#scheduled-updates) lists the worker environments and their secrets.

For a configured development environment, `python data_fetcher.py` in `backend/` runs dashboard ingestion. The independent `python -m scripts.refresh_scenario_state` command requires a PostgreSQL write connection and `FRED_API_KEY`. It appends a validated snapshot. Gemini summary generation uses `GEMINI_API_KEY`. Public scenario evaluation needs no provider keys.

See the [dashboard handoff](../backend/DASHBOARD_REFRESH_HANDOFF.md), [delivery review](../backend/FINAL_DELIVERY_REVIEW.md), [backend notes](../backend/README.md) and [frontend notes](../frontend/README.md) for background.

## HTTP routes

| Method and path | Purpose |
| --- | --- |
| `GET /api/health` | Process liveness. Check actual data endpoints for readiness. |
| `GET /api/overview` | Cached market cards, macro context, regions and sectors. |
| `GET /api/history` | Stored prices and Treasury observations joined by date. Some dates have only a subset of the series. |
| `GET /api/macro` | Stored CPI, unemployment, policy rate and GDP series. |
| `GET /api/summary/daily` | Saved narrative and evidence. Public reads do not initiate generation. |
| `GET /api/scenario` | Day-over-day changes between stored observations. |
| `POST /api/scenario/run` | Hypothetical 21-session projections from a single validated state. |

## Scenario contract

Submit a JSON object of finite numbers. Omitted fields default to zero. Positive inputs denote increases or upside surprises. Limits are inclusive. The [Pydantic contract](../backend/schemas/scenario.py) and [React controls](../frontend/src/context/macroInputs.js) specify the units.

| Request field | Range | Example |
| --- | --- | --- |
| `fed_funds_change_bps` | −100 to 100 bps | 5% to 4.75% gives −25 |
| `cpi_surprise_pct` | −2 to 2 percentage points | 3.5% actual versus 3% expected gives +0.5 |
| `oil_change_pct` | −30 to 30 percent | $80 to $88 gives +10 |
| `gdp_surprise_pct` | −5 to 5 percentage points | 1.5% actual versus 2% expected gives −0.5 |
| `unemployment_change_pct` | −2 to 2 percentage points | 4% to 4.5% gives +0.5 |
| `pmi_change` | −10 to 10 index points | 50 to 52 gives +2 |
| `dxy_change_pct` | −10 to 10 percent | 100 to 101 gives +1 |
| `vix_change_points` | −50 to 100 index points | 20 to 25 gives +5 |

The old `vix_change_pct` field is rejected. Migrating older saved assumptions resets VIX to zero with a notice and preserves the other inputs.

With the preview running, try the following in another terminal. For the separate development API, substitute port 8000.

```bash
curl -fsS http://127.0.0.1:8139/api/scenario/run \
  -H 'Content-Type: application/json' \
  -d '{"oil_change_pct":10}' |
  python -c 'import json,sys; print(json.load(sys.stdin)["calculation_details"]["targets"]["sp500"])'
```

The preview should give approximately −0.527306% for the baseline, −0.468090% for the scenario and +0.059215 percentage points for the difference. An empty object `{}` gives zero incremental effects across all 12 targets. Absolute forecasts can change with the stored state.

### Reading a response

| Response fields | Meaning |
| --- | --- |
| `summary`, `regime`, `explanation` | Summary of the run, state volatility regime and principal drivers. |
| `context`, `state`, `warnings` | Baseline date, horizon, effect type, neutral indicator, snapshot identity, cutoff, age, completed-session lag and warnings. |
| `asset_deltas` | Rounded effects for the S&P 500, Nasdaq, 10-year Treasury yield, DXY, gold and oil. Only `ten_year_yield_bps` uses basis points. |
| `sector_impacts` | Rounded effects for technology, energy, financials, utilities, healthcare and consumer discretionary. |
| `calculation_details`, `projections` | Inputs, model identity, unrounded paired predictions and differences, units and target diagnostics. |
| `asset_contributions` | Eight signed input contributions per asset, submitted values, units, totals and reconciliation errors. |
| `asset_confidence`, `confidence` | Per-asset evidence and a legacy aggregate retained for compatibility. |

The six asset decompositions come from the same invocation as the displayed results. The signed contributions must sum to the unrounded difference within `1e-9` output units. Comparing the total with a two-decimal card allows `0.005000001` units. Inspect the full precision before treating a displayed zero as exact.

### Failure behavior

- **422** covers unknown keys, booleans, numeric strings, unsupported units, non-finite values and out-of-range shocks.
- **429** signals the production request limit. Respect the retry interval.
- **503** can indicate an unavailable model, invalid state or an overloaded service. Check the error detail and worker receipts. The default state limits are two completed NYSE sessions and seven elapsed days. Exceeding either prevents inference.

## Validation

Run from the repository root with the virtual environment active and dependencies installed.

```bash
python -m scenario_modeling.install_bundle
python -m scenario_modeling.run_bundle_smoke_test \
  --bundle scenario_modeling/artifacts/scenario_playground_ridge/v1.0.0 \
  --forbid-training-data
(cd backend && python -m pytest tests -q)
(cd frontend && npm ci && npm run lint -- --max-warnings=0 && npm test && npm run build)
(cd frontend && npx playwright install chromium && npm run test:browser)
```

Use `PLAYWRIGHT_CHANNEL=chrome npm run test:browser` in `frontend/` for installed Chrome. To isolate the test server use `CI=1 PLAYWRIGHT_PORT=5174 npm run test:browser`. Browser tests use mocked API responses. With the local preview running, `node scripts/journey.mjs` from `frontend/` also exercises the built UI, real API and fitted model together.

[Validate](../.github/workflows/validate.yml) runs on pull requests, pushes to main, merge queues and manual dispatch. It checks frontend behavior, isolated backend tests, model integrity, current-state regressions, the generated performance table, the integrated journey and the Docker build. The **Quality gate** requires both jobs to succeed. Configure branch protection separately to require the gate and an up-to-date pull request. Failure artifacts and reports are retained for seven days.

### Model releases

Install only a trusted release. The installer verifies the pinned archive checksum and normalizes ZIP paths. The smoke test checks deterministic predictions, exact neutral effects and reference diagnostics with training data access disabled. Publish a new version for a model change. A data refresh leaves the fitted pipelines intact.

The [performance exporter](../scenario_modeling/export_performance.py) converts the frozen report to [the UI data file](../frontend/src/context/validation-v1.json). Rebuild it with `python -m scenario_modeling.export_performance`. Full training reproduction additionally requires the original datasets and research dependencies described in the [release guide](../RELEASE.md#evidence).
