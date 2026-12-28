# InsightPulse

[**Open the dashboard ↗**](https://insightpulse-8m60.onrender.com/) · [Try a scenario](https://insightpulse-8m60.onrender.com/scenario) · [Watch the two-minute demo](docs/InsightPulse-walkthrough.mp4) · [Run locally](#run-locally)

**What would a 10% jump in oil prices mean for equities, gold and energy stocks?** InsightPulse is a market research dashboard for testing macroeconomic scenarios. Explore historical prices, change the assumptions behind a projection and check the model’s track record.

[![InsightPulse Scenario Playground showing a 10% oil shock, six asset projections and a sector heatmap](docs/screenshots/scenario.png)](https://insightpulse-8m60.onrender.com/scenario)

*The screenshots and walkthrough use an archived dashboard and a July 3, 2024 scenario fixture. The video shows an earlier navigation layout. The hosted demo may take a moment to wake up.*

## Try the oil shock

1. Open **Scenario**, set all eight inputs to zero and click **Run Scenario**. Every incremental impact should be zero. Click **Save displayed run**.
2. Select **Oil shock** and **Run Scenario**. Open **Why this result?** on the S&P 500 card to inspect the signed contributions. Check the research confidence and any warnings.
3. Save the second run and compare it with the first. Swap the runs to reverse the comparison. Export JSON to keep the figures, or share a link to the assumptions.
4. Open **Performance** and select the S&P 500. Compare its average error with its largest miss.

In the archived example, the model projects a **−0.53%** S&P 500 return over 21 trading sessions at baseline and **−0.47%** under the oil shock. The card shows **+0.06%** because the projected return improved by 0.06 percentage points. Both projections are still negative.

[Dashboard](docs/screenshots/dashboard.png) · [Driver breakdown](docs/screenshots/drivers.png) · [Saved comparison](docs/screenshots/comparison.png) · [Validation results](docs/screenshots/performance.png)

## Explore the app

| View | What you can investigate |
| --- | --- |
| [Overview](https://insightpulse-8m60.onrender.com/) | Check daily closes, macro observation dates, yield spreads and a saved market brief. Star assets for a personal watchlist. |
| [Cross-Asset](https://insightpulse-8m60.onrender.com/cross-asset) | Compare two markets on shared dates or review three preset correlations over 60 observations. |
| [Sectors](https://insightpulse-8m60.onrender.com/sectors) | Explore regional performance, rank sector ETFs and compare each with the S&P 500 on shared dates. |
| [Signals](https://insightpulse-8m60.onrender.com/signals) | Inspect historical prices and compare the relative moves of equities, gold and volatility. |
| [Scenario](https://insightpulse-8m60.onrender.com/scenario) | Adjust eight macro assumptions and inspect projections for six assets and six sectors. |
| [Performance](https://insightpulse-8m60.onrender.com/performance) | Compare Ridge against simple forecasts, inspect errors by volatility and examine the largest misses. |

**Data timing.** Daily cards and charts use saved observations. Switch **Market prices** from **Daily closes** to **Intraday quotes** to load TradingView cards for streaming EUR/USD, BTC/USD and ETH/USD and delayed VGK, EWJ and EEM quotes. Those widgets are independent of the historical charts and the scenario model.

## How it works

```mermaid
flowchart LR
    A[Market and macro sources] --> B[Dashboard refresh]
    A --> C[Scenario state refresh]
    B --> D[(PostgreSQL)]
    C --> D
    D --> E[FastAPI]
    F[Versioned Ridge bundle] --> E
    E --> G[React dashboard]
    H[TradingView embeds] --> G
```

- **Data** · Two GitHub Actions workflows maintain the dashboard and model snapshots independently in Supabase PostgreSQL. The dashboard worker calculates metrics and checks Gemini summaries against cited evidence.
- **Serving** · A Docker image on Render serves the Vite build and FastAPI under one origin. A scenario request uses a validated snapshot and 12 fitted scikit-learn pipelines. It makes no external data requests. Missing or expired state returns HTTP 503.
- **Comparison** · React saves runs in the browser and checks snapshot identity, model version and horizon before comparing them. A shared link contains the assumptions and bundle version. The recipient runs them against the available snapshot.

### How much confidence should you place in the numbers?

In [five walk-forward validation windows](markdown_files/scenario_modeling/13_ALL_TARGETS_REPORT.md), **3 of 12 targets** beat their best simple benchmark on mean absolute error across 300 observations per target. The improvements were 2.07% for the S&P 500, 0.93% for energy and 0.04% for consumer discretionary. All three carried low-confidence assessments.

The model estimates historical associations. Its linear structure means the same shock can produce the same incremental effect as the baseline changes. Historical forecast errors cannot establish what a hypothetical event would cause. **For research and education only.**

## Run locally

Use a Git checkout, Python 3.13 and Node.js 22.12+. The first setup downloads dependencies and the [pinned model release](https://github.com/SharanyaBasu/InsightPulse/releases/tag/scenario-playground-ridge-v1.0.0). The local preview needs no provider credentials or hosted database.

```bash
git clone https://github.com/SharanyaBasu/InsightPulse.git
cd InsightPulse
python3.13 -m venv .venv
source .venv/bin/activate
(cd backend && python -m pip install -r requirements.txt)
python -m scenario_modeling.install_bundle
(cd frontend && npm ci && npm run build)
(cd backend && python -m scripts.offline_preview)
```

Open [the preview](http://127.0.0.1:8139/) or [the API explorer](http://127.0.0.1:8139/docs). The preview runs on a temporary copy of the committed database. Keep **Daily closes** selected for an offline walkthrough.

## Further reading

- [Development and API reference](docs/DEVELOPMENT.md) covers Windows setup, separate dev servers, request fields, migrations and tests.
- [Release guide](RELEASE.md) covers deployment, scheduling, service permissions and recovery.
- [Snapshot design](scenario_modeling/CURRENT_MARKET_STATE_HANDOFF.md) explains information cutoffs, data vintages and freshness checks.
- [Model explanations](markdown_files/scenario_modeling/15_EXPLANATIONS_REPORT.md) and [confidence diagnostics](markdown_files/scenario_modeling/16_CONFIDENCE_DIAGNOSTICS_REPORT.md) explain how to interpret individual results.

## Contributors

Sharanya Basu developed the dashboard, integrated the research and application code, and connected CI, deployment and scheduled updates. Khalil Ahmad Qamar implemented validated market state and refresh workflows. Deeptendu Shekhar Ray contributed backtesting, market-condition analysis and uncertainty checks. Lia Moradpour built calculation details, contributions and per-asset confidence. Krishna Jawale contributed presets, evidence-backed summaries, background refresh and route protection.
