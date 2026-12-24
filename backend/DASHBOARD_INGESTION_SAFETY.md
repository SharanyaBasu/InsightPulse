# Dashboard ingestion safety (Task 11)

This corrects pre-existing ingestion defects relative to base
`5f855eb5058960434a34f28e6342c6ee65550718`. It does not run ingestion or repair
Supabase schemas. It does not change Scenario Playground features or scheduling.

## Existing data contract

Yahoo requests the same 39 instruments listed in `providers/yahoo_provider.py`;
each has a corresponding `MarketData` column. No optional-instrument list exists.
`services/ingestion_validation.py:MARKET_COLUMNS` freezes that replacement
contract. Nullable SQL fields accommodate legacy rows, not accidental omission
of instruments when replacing the entire table.

Each requested Yahoo series retains its existing more-than-five-observations
requirement. Prices remain the existing Close selection and units, including
yield-index handling; no new tickers, adjusted-price policy or positivity
requirement is introduced. Cross-market gaps still use the existing common-date
intersection (`concat` then `dropna`). The final replacement requires at least two
dates because `/api/market-data` reads latest and previous rows. It requires
unique, non-null daily dates and finite numeric observations for every field.
Malformed non-null numeric values and infinity are rejected, not silently filled.

FRED still uses CPIAUCSL, UNRATE, FEDFUNDS, GDPC1, DGS2 and DGS10, mapped to CPI,
Unemployment, Fed_Funds_Rate, GDP, DGS2 and DGS10. Each must have usable values.
Genuine raw observation gaps remain allowed: sort, forward-fill and initial
incomplete-row removal preserve mixed-frequency alignment. The final frame must
be nonempty and complete/finite for all six columns; no arbitrary history length
is added. Original observation dates are captured before filling. Legacy callers
may omit or supply partial date metadata; unknown dates are not fabricated.

Finnhub and CoinGecko retain their existing instruments, payloads and append
behavior. Nullable quote fields remain nullable, including Finnhub volume, which
the provider intentionally supplies as None. Zero changes and negative numeric
values are not generically rejected. Non-missing infinite quote values are rejected;
existing None/NaN-to-null and numeric-string conversions remain supported.
Calculated metric definitions are unchanged.

## Replacement and audit transactions

Market/macro validation happens before deletion. Macro source-date metadata is
also checked before DDL or replacement. Insertion/commit errors roll back the
relevant helper transaction; prior committed rows and source dates survive.
Each ingestion workflow still owns its separate data commit and separate
ingestion-run log commit. There is no all-dashboard transaction redesign.

A failure to record success **after** data commit raises LOG_FAILED_AFTER_COMMIT.
It explicitly says data was committed and must not create a false failed/zero-row
run. If data work fails and failure logging also fails, the caller receives
INGESTION_AND_LOGGING_FAILED and a sanitized operational log. No durable audit row
can be promised while its database write is failing. A commit connection error
may have an uncertain server-side outcome; inspect stored data before retrying.
Sessions close through the existing finally blocks.

At Task 11 acceptance the legacy SourceObservation table-creation call was retained
on the session connection. Task 12 subsequently replaced it with the explicit
`002_source_observations.sql` migration, verified PostgreSQL behavior in an isolated
schema, and removed ingestion-time DDL. See `DASHBOARD_RESTORATION_REPORT.md`.
New quote rows require a usable finite price; volume and other intentionally
nullable quote fields remain optional. CoinGecko must return the requested five
coin IDs rather than silently presenting partial coverage as a complete refresh.

## Safe failures and compatibility

Provider boundaries, persisted ingestion errors and public dashboard error paths
use allowlisted messages/codes. They never copy raw request URLs, authorization
headers, tokens, API keys, SQL parameters or connection strings. Exceptions are
re-raised without displaying the raw exception chain. Synthetic-secret tests
cover responses, persistence, console/application logs and propagation. This
closes exposure paths; it does not establish that a real credential leaked.

Successful response shapes, HTTP methods and calculations remain unchanged.
Uncaught dashboard ingestion/provider failures have a sanitized HTTP 503 detail.
`/api/compute/daily` retains its existing error-object response shape and status;
only its error message is sanitized. Summary failure retains its existing 503.

## Public-deployment restrictions (not implemented)

The following existing behaviors require operator authorization or deployment
restrictions before unrestricted public exposure:

- GET `/api/market-data`: provider retrieval and database replacement.
- GET `/api/compute/daily`: provider ingestion by default; even skip_ingestion=true
  can compute and persist market state.
- GET `/api/summary/daily`: refresh_data=true runs ingestion; an uncached normal
  request can generate/persist calculations, market state and an LLM summary.
- GET `/api/overview`: cache refresh/force_refresh can make Yahoo calls; bound
  expensive public use through deployment rate limiting.
- GET `/debug/market_state` and `/debug/summary`: restrict internal diagnostics.

No route, method or authentication framework was changed. For separate approval,
the minimum app-level proposal is an operator-authorization dependency on explicit
refresh/write operations, with cached public reads preserved and a defined policy
for uncached summary generation. Edge allowlisting can restrict these routes
before that policy is implemented. CORS is not authorization. Do not enable debug
tracebacks or HTTP-client wire logging of credential-bearing requests in production.

## Controlled restoration requirements (completed for Task 12)

1. Verify the intended Supabase project, existing schema and permissions without
   exposing credentials. Review a narrowly scoped source_observations migration.
2. Explicitly migrate/verify that table; only then remove ingestion-time creation.
3. Verify PostgreSQL rollback and schema compatibility for all dashboard fields,
   source-date metadata and ingestion-run logging.
4. Obtain explicit authorization for live retrieval/replacement. Run controlled
   ingestion only after these safety tests and schema checks pass; verify row
   counts, original source dates and persisted run outcomes.
5. Treat public endpoint authorization and dashboard scheduling as separately
   approved deployment work, not automatically completed by safe ingestion code.

## Offline verification

From `backend/` in the existing backend environment:

```bash
python -m pytest tests/test_dashboard_ingestion_safety.py tests/test_dashboard_error_sanitization.py -q
python -m pytest tests --ignore=tests/test_scenario_api.py -q -p no:cacheprovider
```

Task 11 acceptance: 62 new tests are included in **212 passing backend tests**.
They cover complete/invalid replacements, sparse observations, rollback, commit
and audit-log failures, nullable quote fields, sanitized synthetic-secret errors,
session cleanup, and six in-process HTTP error/success cases. Existing 24 Windows
TestClient tests remain for Linux CI; the network guard was not weakened.
The 39 focused current-state ML tests and offline Ridge smoke test also passed.
All 14 original bundle files, 25 excluded planning files and four protected refresh
implementation files retained their hashes. No real provider request, shared
database access, migration, training or final-test-label access was performed.
