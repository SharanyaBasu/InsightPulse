# Dashboard refresh: scheduler-ready handoff

Task 13 adds independent dashboard automation. It is not deployed or activated.
It does not run database migrations, backups, model training or Scenario Playground
refreshes. It reuses the existing provider/ingestion functions and daily state and
summary paths, including their validation, transaction and error-sanitization rules.

## Commands

From `backend/` in the existing project environment:

```bash
python -m scripts.refresh_dashboard --check-only
python -m scripts.refresh_dashboard --scheduled
python -m scripts.refresh_dashboard
```

The check is read-only: no providers, Gemini calls or data writes. No flags means
an operator attempt to refresh due components outside the scheduled window, not a
force-refresh of already-current data. The existing `data_fetcher.py` manual path
is unchanged. PostgreSQL is required by the operational CLI; SQLite is test-only.

## Schedule, frequencies and retries

`.github/workflows/dashboard-refresh.yml` has its own `dashboard-refresh`
concurrency group, cancel-in-progress=false, a 20-minute timeout, default-branch
restriction and explicit `DASHBOARD_REFRESH_ENABLED == 'true'` opt-in.

Daily UTC candidates are 00:35, 01:35 and 02:35. These correspond to 20:35, 21:35
and 22:35 EDT, or 19:35 (check-only), 20:35 and 21:35 EST. The CLI allows scheduled
provider work from 20:00 through 23:59 New York. Jobs arriving after midnight
perform only a freshness check; a missed nightly refresh fails that check rather
than silently invoking more providers or Gemini. Manual recovery remains available.
There is no unbounded retry loop. An independent daily 12:49 UTC check runs at
08:49 EDT / 07:49 EST, weekends included.

| Component | Due work |
|---|---|
| Yahoo market data | Latest due NYSE session missing; retain all 39 instruments and common-date alignment. |
| Finnhub equity quotes | A requested symbol lacks a usable snapshot at/after the latest due NYSE close. |
| FRED macro data | Once per Fed business day, or stored observations fail freshness checks. |
| CoinGecko crypto | Once per New York evening/calendar period, including weekends; all five symbols required. |
| Calculated metrics | Source work advanced or stored metrics predate input observations/retrievals. |
| Market state | Stored data changed or the daily state is missing. |
| Summary | Existing daily cache is missing; preserve the existing once-per-day Gemini behavior. |

NYSE holidays, DST and early closes use the existing exchange calendar. Fed
business days are evaluated separately, not assumed to equal equity sessions.
Weekends do not cause redundant equity downloads, but crypto remains daily.
When an attempt succeeds, retries skip current components. A failed provider does
not block attempts for independent providers; derived work is skipped after an
upstream failure rather than publishing a misleading fully refreshed summary.

The daily summary cache is intentionally preserved: a same-day summary created
manually is not automatically regenerated just because later ingestion changes
data. Its existing data_as_of and validation disclosures remain authoritative.
Fallback/unverified summaries are disclosed, not repeatedly sent to Gemini to
force a verified result. No claim of free Gemini usage or an agreed hosting budget
is made; review provider/GitHub quotas, licensing and costs before enablement.

## Stored-data monitoring and outcomes

The checker reads actual market dates, original FRED source dates and per-symbol
quote snapshot timestamps. A successful ingestion log alone cannot make stale
observations current. Metric input watermarks also use actual stored data, so a
post-commit logging failure cannot conceal newer inputs from recomputation.

Operational limits are conservative monitoring rules, not new data/model features:

- Market data and equities must reach the last NYSE session due by the nightly
  period. Early-close timestamps are honored. Intraday live prices are not promised.
- FRED daily yields allow two Fed business days/seven calendar days for publication
  and holidays. Monthly series allow two month-start lags; GDP two quarter-start
  lags. Their original dates are always reported; monthly/quarterly observations
  are not falsely required to have today's date.
- Crypto requires every requested symbol at/after the evening period boundary and
  no more than 36 elapsed hours old. Quote times are existing retrieval timestamps,
  not guaranteed exchange trade timestamps.
- State/summary must cover the due daily period. Evening attempts have retry grace;
  morning checks report missed work as requiring intervention.

JSON receipts distinguish SUCCESS, ALREADY_CURRENT, PARTIAL_FAILURE, FAILED,
FRESHNESS_CHECK and SKIPPED_OUTSIDE_WINDOW, with per-operation outcomes and actual
stored dates. LOGGING_FAILED_AFTER_COMMIT explicitly means data committed but its
success log failed; it does not claim rollback or silently create a false zero-row
failure entry. It also does not claim that a later skipped run repaired that audit.

Exit 0: no immediate intervention (inspect any BEHIND or summary warnings).
Exit 1: an operation/storage/configuration/logging failure. Exit 2: freshness
attention required. Nonzero exits fail the Actions job; fixed annotations and
allowlisted codes never include raw provider errors, credentials or full URLs.

## Operator setup, recovery and boundaries

Prerequisites: the reviewed migrations are applied and verified; the trusted
backend source/dependencies are installed; the intended PostgreSQL target and
server-only permissions are confirmed. Migration commands and private restoration
backups are one-time operator tools, never ordinary scheduled steps.

Configure Actions secrets before enabling the workflow:

- DASHBOARD_DATABASE_URL: intended PostgreSQL URL, mapped only to DATABASE_URL.
- FRED_API_KEY, FINNHUB_API_KEY, COINGECKO_API_KEY, GEMINI_API_KEY: existing providers.

Monitoring only needs the database secret. Provider keys are needed only for due
provider/summary work. Configure approved Gemini model settings explicitly if
overriding the backend's existing defaults; review their quota/cost first.
Do not put any of these secrets in frontend/VITE configuration.

Then deliberately set repository variable DASHBOARD_REFRESH_ENABLED=true, confirm
the workflow is enabled on the default branch, dispatch `mode: check`, and observe
the first approved `mode: refresh` and morning check. None of these settings has
been changed by Task 13. The Scenario Playground workflow is independent and uses
SCENARIO_DATABASE_URL plus FRED_API_KEY; it has its own setup/activation instructions.

After provider outages, repair credentials/connectivity and rerun the existing
command. Previously committed valid data remains available. Check actual source
dates and run outcomes, not insertion timestamps. Repeated logging failures need
operator repair, not a claim of successful audit persistence. Late jobs outside
the window require explicit manual recovery if data is stale.

Concurrency protects this workflow only, not independently invoked API/CLI writes.
Restrict write-triggering GET/debug routes before public deployment and avoid
overlapping operator refreshes. Do not use administrative database credentials as
the final production role. The current TLS/default-role concerns are recorded in
FINAL_DELIVERY_REVIEW.md; no permissions or connection policy were changed here.

GitHub cannot notify if every scheduled run is dropped/disabled. Configure failure
notifications and use an independent dead-man/freshness monitor if a production
availability guarantee is required. No external monitor was configured.

## Verification

Offline worker tests use isolated SQLite and mocked operations. Both workflow YAML
and Bash mode routing are checked. Existing ingestion tests verify empty/partial
payload rejection, rollback, optional fields and sanitized failures. CI runs all
backend tests with SQLite and blocked provider networking; explicit PostgreSQL
acceptance helpers are not automatically collected. See FINAL_DELIVERY_REVIEW.md
for final results, source inventory and tests still awaiting Linux CI.
