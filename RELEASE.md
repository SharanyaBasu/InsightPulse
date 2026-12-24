# InsightPulse release guide

## Run the offline demo

Install the Python and Node dependencies and the pinned Ridge bundle as described in the README. Then run these commands from the repository root.

~~~sh
(cd frontend && npm ci && npm run build)
(cd backend && ../.venv/bin/python -m scripts.offline_preview)
~~~

Open http://127.0.0.1:8139. The preview copies the committed dashboard database into a temporary directory and uses a July 3, 2024 scenario fixture with a July 4 clock. The production server has no fixture or fallback snapshot.

1. Choose a market to check dates, units and returns. Star assets in Watchlist. Open Sectors to rank ETFs and compare each with the S&P 500 on matching dates.
2. Run zero inputs in Scenario. The additional impact should be zero. Choose an oil shock and open an asset’s contributions and research confidence. Calculation details show the two forecasts before rounding.
3. Save a run, edit an input, run again and save. Select two saved runs with the same snapshot, model and horizon. Swap reverses the sign. Restore changes the inputs and preserves the displayed result.
4. Export JSON saves assumptions, results and limitations. Share assumptions creates a URL containing the eight inputs and the bundle version. Anyone with the link can see those inputs. Recipients run them against the available baseline. Saved runs and watchlists stay in the current browser profile.
5. Open Performance to compare Ridge with simple benchmarks. The largest miss illustrates how far the forecast could be from the actual outcome.

## Evidence

The [Step 13 report](markdown_files/scenario_modeling/13_ALL_TARGETS_REPORT.md) provides 300 observations per target in five expanding validation windows. Training outcomes end before the next validation period starts. Regenerate the displayed tables with `python -m scenario_modeling.export_performance`. The table excludes the reserved final test. Keep the later 179-date backtest separate because it uses a consumer staples proxy for utilities and may overlap the locked period.

See [sensitivity and explanations](markdown_files/scenario_modeling/15_EXPLANATIONS_REPORT.md) and [confidence diagnostics](markdown_files/scenario_modeling/16_CONFIDENCE_DIAGNOSTICS_REPORT.md) for model limitations. Historical errors cannot establish the causal effect of hypothetical shocks. The full research reproduction suite needs the original raw, interim and processed files under `data/scenario_playground`, XGBoost 3.3.0 and OpenMP. Fresh provider downloads may differ from those records.

## Production setup

- Back up the target database and test restoration in isolation. Use the README checks for migrations 001 and 002. Confirm the absence of the new tables before applying [migration 003](backend/migrations/003_refresh_jobs.sql) once as the migration owner. Review server grants, identity sequence permissions and row policies. Confirm browser roles have no database access.
- Supply a TLS-verified PostgreSQL DATABASE_URL at runtime through the hosting secret manager. Use read-only access for the public service. Leave ADMIN_TOKEN unset to keep administrative endpoints closed. Keep provider credentials in the workers.
- Configure the [dashboard](backend/DASHBOARD_REFRESH_HANDOFF.md) and [scenario](scenario_modeling/CURRENT_MARKET_STATE_HANDOFF.md) workflows independently. Enable each with its own repository variable, DASHBOARD_REFRESH_ENABLED or SCENARIO_REFRESH_ENABLED, set to true after provisioning and testing. Leave REFRESH_SCHEDULER=0 for Actions. A standalone installation can opt into the in-app scheduler instead. Scheduled and manual dashboard refreshes share a database lease. Check-only mode performs no writes. Inspect receipts after activation and the next scheduled check.
- The API rejects missing or incompatible snapshots and returns 503 when data exceeds the default limits of two completed sessions or seven days. The public refresh button reads the latest saved summary.
- Use managed HTTPS, ingress request size and rate limits, trusted proxy configuration, provider spending controls and error monitoring. The single-process limiter adds a second layer. Confirm redistribution rights before making market data public.

## Delivery and rollback

Build from the repository root. The container serves React and FastAPI from one origin. Local databases, credentials and preview fixtures are excluded.

~~~sh
docker build -t "insightpulse:$(git rev-parse HEAD)" .
docker run --rm -p 127.0.0.1:8000:8000 --env DATABASE_URL "insightpulse:$(git rev-parse HEAD)"
~~~

Check /api/health for liveness. From frontend, run `node scripts/journey.mjs` against the local preview, or set STAGING_URL to an approved staging URL. The check exercises neutral and changed scenarios, explanations, comparisons, shared inputs and a real rejection for invalid inputs. It simulates a 503 to verify failed reruns preserve earlier results. For local Chrome set PLAYWRIGHT_CHANNEL=chrome. For an offline recording, set RECORD_DIR to an empty directory.

Require pull requests, an up-to-date branch and **Quality gate** on main. Promote only the exact validated revision. Record its image digest, test a restart and check a real scenario and refresh receipts. To roll back, pause newly introduced workers and restore traffic to the previous image digest. Preserve existing data and use the reviewed backup recovery procedure if necessary.

## Contributions

Khalil implemented validated state and independent refresh workflows. Deeptendu contributed backtests, market-condition evaluation and uncertainty checks. Lia built calculation details, contributions and per-asset confidence. Krishna contributed presets, evidence-backed summaries, background refresh and route protection. The integration branch combines their work with saved runs, comparisons, performance reporting, watchlists, sector exploration and release verification.
