# InsightPulse

Explore market data, test eight macro assumptions and inspect Ridge projections across six assets and six sectors. The [release guide](RELEASE.md) covers the offline preview, saved runs, model performance, comparison, refresh workers and deployment.

[Watch the two-minute walkthrough](docs/InsightPulse-walkthrough.mp4) · [Dashboard](docs/screenshots/dashboard.png) · [Scenario](docs/screenshots/scenario.png) · [Drivers](docs/screenshots/drivers.png) · [Comparison](docs/screenshots/comparison.png) · [Performance](docs/screenshots/performance.png)

The walkthrough and screenshots use an archived dashboard and a July 2024 scenario fixture.

## Teammate setup

Use `main` after the implementation PR is merged, or its reviewed branch during
review. Use **Python 3.13** (the pinned inference
runtime requires at least 3.12) and **Node 22.12+**. Frontend versions are recorded
in the lockfile; use `npm ci`.

From the repository root, in macOS/Linux or Git Bash:

```bash
git pull origin main
python3.13 -m venv .venv
source .venv/bin/activate
# Windows Git Bash: source .venv/Scripts/activate
cd backend
python -m pip install -r requirements.txt
cp .env.example .env
# Fill in your own API keys in .env before ingestion or summary generation.
python init_db.py
cd ..
python -m scenario_modeling.install_bundle
python -m scenario_modeling.run_bundle_smoke_test --bundle scenario_modeling/artifacts/scenario_playground_ridge/v1.0.0 --forbid-training-data
```

`init_db.py` excludes the protected scenario snapshot table. On PostgreSQL, use the separate migrations for [refresh records](backend/migrations/003_refresh_jobs.sql) and `source_observations`. The latter
requires `python -m scripts.migrate_source_observations --check` from `backend/`;
see `backend/DASHBOARD_RESTORATION_REPORT.md` for the reviewed migration and
restoration evidence. For Scenario Playground PostgreSQL setup, run
`python -m scripts.migrate_scenario_state --check` from `backend/`, and apply the
explicit migration with `--apply` only against the intended database. See
`scenario_modeling/CURRENT_MARKET_STATE_HANDOFF.md` for the separate refresh setup.

GitHub Actions runs the two refresh workers independently. See the [scheduled updates guide](RELEASE.md#scheduled-updates) for credentials, data timing and recovery.
See `backend/DASHBOARD_REFRESH_HANDOFF.md` for dashboard setup and
`backend/FINAL_DELIVERY_REVIEW.md` for the exact PR inventory, validation evidence
and public-deployment gates. Do not enable scheduled writes before operator setup.

On Windows, create the environment with `py -3.13 -m venv .venv` and activate it
in PowerShell with `.\.venv\Scripts\Activate.ps1`; use `Copy-Item` instead of `cp`.

Start the backend with the environment active:

```bash
cd backend
python -m uvicorn app:app --host 127.0.0.1 --port 8000
```

In another terminal from the repository root:

```bash
cd frontend
npm ci
npm run dev
```

Open <http://127.0.0.1:5173/>. Scenario requests need the model bundle and a compatible,
sufficiently fresh stored scenario snapshot, but make no provider calls. The
independent backend command `python -m scripts.refresh_scenario_state` requires
PostgreSQL DATABASE_URL and FRED_API_KEY to populate that snapshot. See
[the current-state handoff](scenario_modeling/CURRENT_MARKET_STATE_HANDOFF.md).
Dashboard data comes from the configured database; the repository's existing
database snapshot may be old. Refresh it with `python data_fetcher.py` from
`backend/` after configuring the provider keys. Gemini requires `GEMINI_API_KEY`;
summary generation uses stored market evidence and shows its observation dates.

The model downloader checks the pinned release checksum and handles the ZIP's
Windows paths on macOS/Linux. The bundle, virtual environments, `.env`, browser
storage, and locally refreshed database are not included in this source update.
Market data and LLM wording can vary; the fixed model bundle is reproducible.

Validation: run `python -m pytest tests -q` from `backend/`, then `npm test`,
`npm run lint`, and `npm run build` from `frontend/`. For browser tests, run
`npx playwright install chromium` once and then `npm run test:browser`.
See [backend setup](backend/README.md) and [frontend setup](frontend/README.md).

## Scenario Playground v1

The Scenario Playground lets users explore how a set of hypothetical macroeconomic shocks could affect major assets and market sectors. On the `/scenario` page, adjust the macro inputs and select **Run Scenario**. Saving the inputs is optional: the run uses the values currently shown in the form, including unsaved changes.

Results remain hidden until a scenario is run. Each run sends the eight inputs to `POST /api/scenario/run` and displays a scenario summary, regime, projected asset moves, sector impacts, and an explanation of the principal drivers. Expand an asset’s research confidence to see its historical forecast performance, training input support, baseline freshness, and model warnings. These diagnostics provide qualitative limits on interpretation. Historical forecast errors cannot quantify uncertainty in the hypothetical impact.

### How the model works

Version 1 uses 12 trained Ridge pipelines from the separately versioned model
bundle. The API evaluates eight hypothetical shocks against the latest compatible
validated stored state over a 21-trading-day horizon. Missing or expired state
returns 503, never an implicit June fallback. Results show the additional impact
relative to that baseline; zero inputs therefore produce zero incremental impact.
The bundled model uses historical predictive associations, not causal estimates,
and does not retrieve live data or retrain during inference. The earlier rule
engine remains available for explicit tests but is not the default API engine.

The output is for exploration and educational use only. It is not financial advice and should not be used as the sole basis for an investment decision.

### Inputs

All request fields are numeric.

| Field | Meaning | Unit |
| --- | --- | --- |
| `fed_funds_change_bps` | Hypothetical change in the federal funds rate | Basis points (bps) |
| `cpi_surprise_pct` | CPI result relative to expectations | Percentage points |
| `oil_change_pct` | Change in the oil price | Percent (%) |
| `gdp_surprise_pct` | GDP growth result relative to expectations | Percentage points |
| `unemployment_change_pct` | Change in the unemployment rate | Percentage points |
| `pmi_change` | Change in the PMI index | Index points |
| `dxy_change_pct` | Change in the U.S. Dollar Index | Percent (%) |
| `vix_change_points` | Change in the VIX | Index points |

Positive values represent increases or upside surprises; negative values represent decreases or downside surprises.

### Response

| Field | Meaning |
| --- | --- |
| `summary` | Short interpretation of the projected market environment |
| `regime` | Regime associated with the validated stored model state |
| `confidence` | Legacy aggregate field retained for compatibility |
| `asset_deltas` | Projected changes for the S&P 500, NASDAQ, 10-year yield, DXY, gold, and oil |
| `asset_confidence` | Same-run research confidence diagnostics keyed by asset |
| `asset_contributions` | Same-run, per-input Ridge contribution decomposition for every asset result |
| `sector_impacts` | Projected percentage impacts for technology, energy, financials, utilities, healthcare, and consumer discretionary |
| `explanation` | Explanation of the model drivers and research limitations |
| `context` | Baseline date, horizon, effect type and neutral-input indicator |
| `calculation_details` | Submitted inputs, model identity and twelve unrounded calculations |
| `warnings` | Deduplicated model freshness warnings |
| `state` | Stored snapshot ID, dates, age, session lag and source warnings |
| `projections` | All 12 targets' unrounded baseline, scenario and increment, with units, confidence, warnings and drivers |

Values under `asset_deltas` are percentages except for `ten_year_yield_bps`, which is expressed in basis points. Values under `sector_impacts` are percentages.

Each `asset_contributions` entry includes all eight submitted inputs, their
full-precision signed model contributions, the unrounded model total, the
two-decimal displayed total, and reconciliation metadata. For example:

```json
{
  "asset_contributions": {
    "sp500": {
      "unit": "percent",
      "unrounded_total": -0.734218,
      "displayed_total": -0.73,
      "contributions": [
        {
          "input_key": "fed_funds_change_bps",
          "label": "Fed Funds Rate Change",
          "submitted_value": 50,
          "input_unit": "basis points",
          "contribution": -0.214327
        }
      ],
      "contribution_sum": -0.734218,
      "reconciliation_error": 0.0,
      "reconciliation_tolerance": 1e-9,
      "display_reconciliation_error": 0.004218,
      "display_rounding_tolerance": 0.005000001
    }
  }
}
```

The API returns all eight contribution rows for each of the six assets; the
example is abbreviated. Contributions and totals are produced by the same model
invocation. Full-precision contributions reconcile to the unrounded result
within `1e-9`; comparison with the two-decimal card allows `0.005000001` output
units for rounding. Contributions describe predictive Ridge associations and
must not be interpreted as proven causes.

### Manual API test

Start the backend from the `backend` directory:

```bash
python -m uvicorn app:app --reload
```

Then submit a risk-off scenario from another terminal:

```bash
curl -X POST http://127.0.0.1:8000/api/scenario/run \
  -H "Content-Type: application/json" \
  -d '{
    "fed_funds_change_bps": 50,
    "cpi_surprise_pct": 0.5,
    "oil_change_pct": 10,
    "gdp_surprise_pct": -1,
    "unemployment_change_pct": 0.5,
    "pmi_change": -4,
    "dxy_change_pct": 2,
    "vix_change_points": 30
  }'
```

A successful request returns HTTP 200 and the response fields above. The interactive contract is at [http://127.0.0.1:8000/docs](http://127.0.0.1:8000/docs). Serving requires a compatible fresh database snapshot and the verified bundle, but no external provider calls or provider API keys.

### Model versioning

Publish future models as new verified bundle versions. Refreshes append new
compatible market-state snapshots to the database without changing the bundle.

Scenario input units: CPI, GDP growth, and unemployment shocks use percentage
points; Fed funds uses basis points; PMI and VIX use index points; oil and DXY
use percent changes. For example, unemployment from 4% to 4.5% is +0.5
percentage points, and VIX from 20 to 25 is +5 index points. The legacy
`vix_change_pct` API field is rejected with HTTP 422; clients must explicitly
submit `vix_change_points`. Saved browser inputs from the previous unit contract
retain other shocks but reset VIX to zero with a notice.

## Validation and merge gate (Phase 5)

[Validate](.github/workflows/validate.yml) runs on every pull request, pushes to
`main`, merge queues, and manual dispatch. It requires no provider secrets:

- **Frontend checks:** clean lockfile install, zero-warning lint, unit tests,
  production build, and Chromium browser journeys (dashboard, comparisons,
  neutral/changed scenarios, API failures, mobile and keyboard use).
- **Backend and model checks:** Python 3.13 dependencies, a fresh download of the
  pinned release ZIP with SHA-256 verification, the existing model smoke test,
  and backend tests. Tests use isolated SQLite and block network connections;
  Yahoo, FRED and Gemini failures are simulated. The model smoke test verifies
  deterministic output, exact neutral effects, reference explanations and
  confidence, and forbids retraining and training-data reads.
- **Quality gate:** fails unless both preceding jobs succeed, including when
  either job is cancelled or skipped. Browser traces/screenshots on failure and
  backend/model reports are retained for seven days. Tests do not auto-retry.

To enforce the gate, after this workflow has been pushed and run once, a repository
admin must configure **Settings → Rules → Rulesets** (or branch protection) for
`main`: require a pull request, require **Quality gate**, and require the branch
to be up to date. Avoid bypass permissions for normal merges. A workflow file
alone does not turn on repository protection. Any future deployment workflow
must depend on successful validation for the same commit. No deployment workflow
or hosted branch-protection setting is created by the local validation setup.

Local checks (with the root virtual environment active):

```bash
python -m scenario_modeling.install_bundle
python -m scenario_modeling.run_bundle_smoke_test --bundle scenario_modeling/artifacts/scenario_playground_ridge/v1.0.0 --forbid-training-data
cd backend
python -m pip install -r requirements.txt
python -m pytest tests -q
cd ../frontend
npm ci
npm run lint -- --max-warnings=0
npm test
npm run build
npx playwright install chromium
npm run test:browser
```

For local testing with installed Chrome, use
`PLAYWRIGHT_CHANNEL=chrome npm run test:browser`. CI uses Playwright's matching
Chromium build and always starts its own frontend server. To reproduce CI locally
without using your running dev server, run
`CI=1 PLAYWRIGHT_PORT=5174 npm run test:browser` after installing Chromium.
Browser tests mock API
responses to stay deterministic; HTTP backend tests and the separate real-bundle
smoke test cover the actual request contract and model execution.

Scenario requests reject unknown fields, booleans, numeric strings, non-finite
values and values outside the documented bounds with HTTP 422. A missing or
invalid model bundle returns an actionable HTTP 503 instead of an opaque 500.
