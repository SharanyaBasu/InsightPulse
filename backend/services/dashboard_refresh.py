"""Bounded dashboard maintenance; independent of Scenario Playground refresh."""
import contextlib
from datetime import UTC, datetime, time, timedelta
import io
import math
import os

from sqlalchemy import func, select, text

from db import SessionLocal
from models import (CalculatedMetric, CryptoQuote, EquityQuote, IngestionRun,
                    MacroData, MarketData, MarketState, MarketSummary, SourceObservation)
from providers.finnhub_provider import FINNHUB_SYMBOLS
from scenario_modeling.src.current_state_sources import NY
from scenario_modeling.src.current_state_timing import _calendar, _fed_days
from services.dashboard_errors import safe_error

CRYPTO_SYMBOLS = ("BTC", "ETH", "SOL", "BNB", "XRP")
QUOTE_KEYS = {"equity_quotes": "FINNHUB_API_KEY", "crypto_quotes": "COINGECKO_API_KEY"}
JOBS = {"market_data": "market_data_refresh", "macro_data": "macro_data_refresh",
        "equity_quotes": "equity_quotes_refresh", "crypto_quotes": "crypto_quotes_refresh"}


def _instant(value):
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def _period(now):
    local = now.astimezone(NY)
    return local.date() if local.hour >= 20 else local.date() - timedelta(days=1)


def _latest_quotes(db, model, symbols):
    latest = select(model.symbol, func.max(model.timestamp).label("stamp")).where(
        model.symbol.in_(symbols)).group_by(model.symbol).subquery()
    rows = db.execute(select(model).join(latest, (model.symbol == latest.c.symbol) &
                      (model.timestamp == latest.c.stamp)).order_by(model.id.desc())).scalars()
    result = {}
    for row in rows:
        result.setdefault(row.symbol, row)
    return result


def inspect_dashboard(*, now, session_factory=None):
    """Read-only health and due-work plan from stored observations, not fetch time.

    Monthly FRED series tolerate their normal reporting lag (two month starts),
    GDP two quarter starts, and daily yields two Fed business days/seven days.
    These are monitoring limits, not changes to ingestion or ML definitions.
    """
    if now.utcoffset() is None:
        raise ValueError("Timezone required")
    period = _period(now)
    local = now.astimezone(NY)
    start = local.date() - timedelta(days=45)
    closes = _calendar("NYSE", start, local.date())
    completed = closes[closes <= now]
    due = completed[[stamp.astimezone(NY).date() <= period for stamp in completed]]
    expected = due.iloc[-1].to_pydatetime()
    fed = _fed_days(start, period)
    expected_fed = fed[-1]
    components, plan = {}, {}
    disabled = {name for name, key in QUOTE_KEYS.items()
                if os.getenv("OPTIONAL_QUOTE_FEEDS") == "1" and not os.getenv(key)}
    try:
        factory = session_factory or SessionLocal
        with factory() as db:
            if db.get_bind().dialect.name == "postgresql":
                db.execute(text("SET TRANSACTION READ ONLY"))
            market = db.execute(select(MarketData).order_by(MarketData.date.desc()).limit(1)).scalar_one_or_none()
            macro = db.execute(select(MacroData).order_by(MacroData.date.desc()).limit(1)).scalar_one_or_none()
            observations = {row.metric: row.observed_on for row in db.execute(select(SourceObservation)).scalars()}
            runs = dict(db.execute(select(IngestionRun.job_name, func.max(IngestionRun.finished_at)).where(
                IngestionRun.status == "success").group_by(IngestionRun.job_name)).all())
            metrics_at = db.scalar(select(func.max(CalculatedMetric.created_at)))
            state_day = db.scalar(select(func.max(MarketState.date)))
            summary_row = db.execute(select(MarketSummary).order_by(MarketSummary.date.desc()).limit(1)).scalar_one_or_none()
            summary_day = summary_row.date if summary_row else None
            raw_validation = summary_row.summary.get("validation", {}).get("status") if summary_row and isinstance(summary_row.summary, dict) else None
            summary_validation = raw_validation if raw_validation in ("verified", "unverified", "fallback") else "unknown"
            quotes = {"equity_quotes": _latest_quotes(db, EquityQuote, FINNHUB_SYMBOLS),
                      "crypto_quotes": _latest_quotes(db, CryptoQuote, CRYPTO_SYMBOLS)}
        market_fields = set(MarketData.__table__.columns.keys()) - {"id", "date"}
        market_valid = market is not None and all(getattr(market, key) is not None and
            math.isfinite(getattr(market, key)) for key in market_fields)
        bar_close = _calendar("NYSE", market.date, market.date) if market is not None else None
        market_valid = market_valid and len(bar_close) == 1 and bar_close.iloc[0] <= now
        market_current = market_valid and market.date >= expected.astimezone(NY).date() and market.date <= now.astimezone(NY).date()
        components["market_data"] = dict(current=market_current, observed_on=market.date.isoformat() if market else None)
        plan["market_data"] = not market_current
        macro_current = macro is not None and all(getattr(macro, key) is not None and math.isfinite(getattr(macro, key))
            for key in ("cpi", "unemployment", "fed_funds_rate", "gdp", "two_year_yield", "ten_year_yield"))
        expected_keys = {"CPI", "Unemployment", "Fed_Funds_Rate", "GDP", "DGS2", "DGS10"}
        macro_current = macro_current and set(observations) == expected_keys
        for key, day in observations.items():
            macro_current = macro_current and day <= now.astimezone(NY).date()
            if key in ("DGS2", "DGS10"):
                macro_current = macro_current and sum(day < other <= expected_fed for other in fed) <= 2 and (period - day).days <= 7
            elif key == "GDP":
                lag = (period.year - day.year) * 4 + (period.month - 1) // 3 - (day.month - 1) // 3
                macro_current = macro_current and lag <= 2
            else:
                macro_current = macro_current and (period.year - day.year) * 12 + period.month - day.month <= 2
        components["macro_data"] = dict(current=bool(macro_current), original_observation_dates={key:day.isoformat() for key,day in observations.items()})
        last_macro = runs.get(JOBS["macro_data"])
        plan["macro_data"] = not macro_current or last_macro is None or _instant(last_macro).astimezone(NY).date() < expected_fed
        for name, symbols in (("equity_quotes", FINNHUB_SYMBOLS), ("crypto_quotes", CRYPTO_SYMBOLS)):
            if name in disabled:
                components[name] = dict(enabled=False, current=None)
                plan[name] = False
                continue
            rows = quotes[name]
            threshold = expected if name == "equity_quotes" else datetime.combine(period, time(20), NY)
            valid = set(rows) == set(symbols) and all(row.price is not None and math.isfinite(row.price)
                and threshold <= _instant(row.timestamp) <= now for row in rows.values())
            if name == "crypto_quotes":
                valid = valid and all(now - _instant(row.timestamp) <= timedelta(hours=36) for row in rows.values())
            components[name] = dict(current=valid, symbols=len(rows), oldest_snapshot_at=
                min(_instant(row.timestamp) for row in rows.values()).isoformat() if rows else None)
            plan[name] = not valid
        active_jobs = {job for name, job in JOBS.items() if name not in disabled}
        inputs = [_instant(stamp) for job, stamp in runs.items() if job in active_jobs]
        # Audit logging can fail AFTER a data commit. Never infer input freshness
        # solely from successful-run logs and then publish yesterday's metrics.
        inputs.extend(_instant(row.timestamp) for name, rows in quotes.items() if name not in disabled for row in rows.values())
        if market is not None and len(bar_close) == 1:
            inputs.append(bar_close.iloc[0].to_pydatetime())
        if macro is not None:
            inputs.append(datetime.combine(macro.date, time(), UTC))
        latest_input = max(inputs, default=None)
        metric_current = metrics_at is not None and _instant(metrics_at) <= now and (latest_input is None or _instant(metrics_at) >= latest_input)
        components["calculated_metrics"] = dict(current=metric_current, computed_at=_instant(metrics_at).isoformat() if metrics_at else None)
        components["market_state"] = dict(current=state_day is not None and period <= state_day <= local.date(), generated_on=state_day.isoformat() if state_day else None)
        components["market_summary"] = dict(current=summary_day is not None and period <= summary_day <= local.date(),
            generated_on=summary_day.isoformat() if summary_day else None, validation=summary_validation)
    except Exception:
        return dict(status="UNAVAILABLE", attention_required=True, code="DASHBOARD_STORAGE_OR_VALIDATION_FAILED")
    behind = [name for name, record in components.items() if name not in disabled and not record["current"]]
    # Allow the bounded evening attempts; the morning check alerts on any missed
    # nightly work. Weekends still require crypto/state/summary, not new equities.
    grace = local.date() == period and local.hour >= 20
    return dict(status="CURRENT" if not behind else "BEHIND", attention_required=bool(behind) and not grace,
                period=period.isoformat(), expected_market_date=expected.astimezone(NY).date().isoformat(),
                expected_fed_business_date=expected_fed.isoformat(), components=components,
                behind=behind, due=plan)


def run_dashboard(*, now=None, scheduled=False, check_only=False, session_factory=None, operations=None):
    """Existing per-operation commits; no providers for current work or checks."""
    clock = (lambda: now) if now is not None else (lambda: datetime.now(UTC))
    instant = clock()
    before = inspect_dashboard(now=instant, session_factory=session_factory)
    if before["status"] == "UNAVAILABLE":
        return dict(status="FAILED", freshness=before), 1
    if check_only or (scheduled and instant.astimezone(NY).hour < 20):
        return dict(status="FRESHNESS_CHECK" if check_only else "SKIPPED_OUTSIDE_WINDOW", freshness=before), 2 if before["attention_required"] else 0
    if operations is None:
        import data_fetcher
        import app
        operations = {
            "market_data": data_fetcher.get_market_data, "macro_data": data_fetcher.get_macro_data,
            "equity_quotes": data_fetcher.get_equity_quotes, "crypto_quotes": data_fetcher.get_crypto_quotes,
            "calculated_metrics": data_fetcher.get_calculated_metrics,
            "market_state": app.rebuild_stored_state,
            "market_summary": app.publish_stored_summary,
        }
    results, changed, failed = {}, False, False
    def execute(name):
        nonlocal changed, failed
        try:
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                result = operations[name]()
            if isinstance(result, dict) and "error" in result:
                raise RuntimeError("Stored-data computation failed")
            receipt = dict(status="SUCCESS")
            if name in JOBS or name == "calculated_metrics":
                receipt["rows"] = len(result) if hasattr(result, "__len__") else result
            if name == "market_summary":
                raw = result.get("validation", {}).get("status")
                receipt["validation"] = raw if raw in ("verified", "unverified", "fallback") else "unknown"
            results[name] = receipt
            changed = True
        except Exception as exc:
            error = safe_error(exc)
            status = "LOGGING_FAILED_AFTER_COMMIT" if error.code == "LOG_FAILED_AFTER_COMMIT" else "FAILED"
            results[name] = dict(status=status, code=error.code, message=str(error))
            failed = True
    for name in JOBS:
        if before["components"][name].get("enabled") is False:
            results[name] = dict(status="NOT_CONFIGURED")
        elif before["due"][name]: execute(name)
        else: results[name] = dict(status="ALREADY_CURRENT")
    for name in ("calculated_metrics", "market_state", "market_summary"):
        if failed:
            results[name] = dict(status="SKIPPED_UPSTREAM_FAILURE")
        elif name != "market_summary" and (changed or not before["components"][name]["current"]):
            execute(name)
        elif name == "market_summary" and not before["components"][name]["current"]:
            execute(name)
        else:
            results[name] = dict(status="ALREADY_CURRENT")
    after = inspect_dashboard(now=clock(), session_factory=session_factory)
    if failed:
        return dict(status="PARTIAL_FAILURE", operations=results, freshness=after), 1
    if after["status"] == "UNAVAILABLE":
        return dict(status="FAILED", operations=results, freshness=after), 1
    return dict(status="SUCCESS" if changed else "ALREADY_CURRENT", operations=results, freshness=after), 2 if after["attention_required"] else 0
