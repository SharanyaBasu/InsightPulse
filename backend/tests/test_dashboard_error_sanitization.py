"""Synthetic-secret regression tests; never read real credentials/providers."""
from datetime import date
import json
import os
from pathlib import Path
import subprocess
import sys
from unittest.mock import Mock

import pandas as pd
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import app
import data_fetcher
from models import IngestionRun, MarketData
from providers import coingecko_provider, finnhub_provider, fred_provider, yahoo_provider
from services.dashboard_errors import DashboardDataError


SECRET = "synthetic-sensitive-sentinel"
RAW = (f"https://provider.invalid/quote?token={SECRET}&api_key={SECRET} "
       f"Authorization: Bearer {SECRET} postgresql://user:{SECRET}@private.invalid/postgres")


@pytest.mark.parametrize("kind", ["finnhub", "coingecko", "fred", "yahoo"])
def test_provider_propagation_console_and_logs_never_include_raw_secrets(monkeypatch, capsys, caplog, kind):
    for key in ("FRED_API_KEY", "FINNHUB_API_KEY", "COINGECKO_API_KEY"):
        monkeypatch.setenv(key, SECRET)
    failure = Mock(side_effect=RuntimeError(RAW))
    if kind == "yahoo":
        monkeypatch.setattr(yahoo_provider, "download_history", failure)
        function = yahoo_provider.fetch_market_data
    elif kind == "fred":
        monkeypatch.setattr(fred_provider, "Fred", lambda **kw: Mock(get_series=failure))
        monkeypatch.setattr(fred_provider.time, "sleep", lambda _: None)
        function = fred_provider.fetch_macro_data
    else:
        module = finnhub_provider if kind == "finnhub" else coingecko_provider
        monkeypatch.setattr(module.requests, "get", failure)
        function = module.fetch_equity_quotes if kind == "finnhub" else module.fetch_crypto_quotes
    with pytest.raises(DashboardDataError) as error:
        function()
    captured = capsys.readouterr()
    output = str(error.value) + captured.out + captured.err + caplog.text
    assert SECRET not in output and "postgresql://" not in output and "Authorization:" not in output
    assert error.value.__suppress_context__


@pytest.mark.parametrize("function,upstream", [
    ("get_market_data", "fetch_market_data"), ("get_macro_data", "fetch_macro_data"),
    ("get_crypto_quotes", "fetch_crypto_quotes"), ("get_equity_quotes", "fetch_equity_quotes"),
    ("get_calculated_metrics", "refresh_calculated_metrics"),
])
def test_failed_ingestion_persists_safe_error_preserves_rows_and_closes(monkeypatch, capsys, caplog, function, upstream):
    engine = create_engine("sqlite://")
    IngestionRun.__table__.create(engine)
    MarketData.__table__.create(engine)
    factory = sessionmaker(bind=engine)
    with factory.begin() as db:
        db.add(MarketData(date=date(2020, 1, 1), sp500=99.0))
    session = factory()
    close = Mock(wraps=session.close)
    monkeypatch.setattr(session, "close", close)
    monkeypatch.setattr(data_fetcher, "SessionLocal", lambda: session)
    monkeypatch.setattr(data_fetcher, upstream, Mock(side_effect=RuntimeError(RAW)))
    try:
        with pytest.raises(DashboardDataError) as error:
            getattr(data_fetcher, function)()
        close.assert_called_once()
        with factory() as db:
            run = db.query(IngestionRun).one()
            assert run.status == "failed" and run.rows_written == 0
            assert SECRET not in run.error_message and "postgresql://" not in run.error_message
            assert db.query(MarketData).one().sp500 == 99.0
        captured = capsys.readouterr()
        assert SECRET not in str(error.value) + captured.out + captured.err + caplog.text
    finally:
        engine.dispose()


def test_failed_ingestion_and_failed_failure_log_are_reported_explicitly(monkeypatch, caplog):
    session = Mock()
    monkeypatch.setattr(data_fetcher, "SessionLocal", lambda: session)
    monkeypatch.setattr(data_fetcher, "fetch_equity_quotes", Mock(side_effect=RuntimeError(RAW)))
    monkeypatch.setattr(data_fetcher, "record_ingestion_run", Mock(side_effect=RuntimeError(RAW)))
    with pytest.raises(DashboardDataError) as error:
        data_fetcher.get_equity_quotes()
    assert error.value.code == "INGESTION_AND_LOGGING_FAILED"
    assert SECRET not in caplog.text + str(error.value)
    session.close.assert_called_once()


def test_direct_error_log_call_cannot_persist_a_credential_string():
    from datetime import datetime
    from services.ingestion_service import record_ingestion_run
    engine = create_engine("sqlite://")
    IngestionRun.__table__.create(engine)
    try:
        with sessionmaker(bind=engine)() as db:
            record_ingestion_run(db, "finnhub", "test", datetime(2026, 1, 1),
                                 datetime(2026, 1, 1), "failed", 0, 0, error_message=RAW)
            assert SECRET not in db.query(IngestionRun).one().error_message
    finally:
        engine.dispose()


def test_overview_and_compute_errors_are_sanitized_without_changing_success_shapes(monkeypatch, caplog):
    monkeypatch.setattr(app, "build_overview_snapshot", Mock(side_effect=RuntimeError(RAW)))
    with pytest.raises(DashboardDataError) as error:
        app.api_overview()
    assert SECRET not in str(error.value)
    monkeypatch.setattr(app, "INGESTION_STEPS", (("equity_quotes", Mock(side_effect=RuntimeError(RAW))),))
    with pytest.raises(DashboardDataError) as failed:
        app._perform_refresh()
    assert SECRET not in str(failed.value) + caplog.text
    monkeypatch.setattr(app, "build_overview_snapshot", lambda **kw: {"cards": [], "as_of": "2026-01-01"})
    assert json.loads(app.api_overview().body) == {"cards": [], "as_of": "2026-01-01"}


def test_market_success_and_ingestion_report_contracts_unchanged(monkeypatch):
    frame = pd.DataFrame({key: [1.0, 2.0] for key in ("SP500", "NASDAQ", "Gold", "USD_Index")})
    monkeypatch.setattr(app, "get_market_data", lambda: frame)
    result = app.market_data()
    assert set(result) == {"latest", "sentiment", "score"}
    monkeypatch.setattr(app, "INGESTION_STEPS", (("market_data", lambda: frame), ("calculated_metrics", lambda: 7)))
    assert app._run_daily_ingestion() == [
        {"step": "market_data", "status": "success", "rows": 2},
        {"step": "calculated_metrics", "status": "success", "rows": 7},
    ]


def test_summary_cache_database_error_is_sanitized(monkeypatch):
    from fastapi import HTTPException
    monkeypatch.setattr(app, "SessionLocal", Mock(side_effect=RuntimeError(RAW)))
    with pytest.raises(HTTPException) as error:
        app.summary_daily()
    assert error.value.status_code == 503 and SECRET not in error.value.detail
    assert error.value.__suppress_context__


def test_semantic_verifier_failure_does_not_print_credentials(monkeypatch, capsys):
    import llm_summary
    monkeypatch.setattr(llm_summary, "_generate_content", Mock(side_effect=RuntimeError(RAW)))
    result = llm_summary.verify_summary_with_llm({}, {})
    assert result["error"] is True and SECRET not in capsys.readouterr().out


def test_actual_http_dashboard_errors_are_safe_without_network_or_database():
    script = r'''
import asyncio
import socket
from unittest.mock import Mock, patch
def forbidden(*args, **kwargs):
    raise AssertionError("Network/database access forbidden")
async def check():
    with patch.object(socket.socket, "connect", forbidden), patch.object(socket.socket, "connect_ex", forbidden):
        import httpx
        import pandas as pd
        import app
        from services.dashboard_errors import DashboardDataError
        from sqlalchemy.engine import Engine
        secret = "synthetic-sensitive-sentinel"
        with patch.object(Engine, "connect", forbidden), \
             patch.object(app, "get_market_data", Mock(side_effect=DashboardDataError("PROVIDER_FAILED"))), \
             patch.object(app, "build_overview_snapshot", Mock(side_effect=RuntimeError(secret))), \
             patch.object(app, "SessionLocal", Mock(side_effect=RuntimeError(secret))), \
             patch.object(app, "INGESTION_STEPS", (("equity_quotes", Mock(side_effect=RuntimeError(secret))),)):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app.app, raise_app_exceptions=False), base_url="http://isolated") as client:
                for path, code, key in (("/api/market-data",503,"detail"), ("/api/overview",503,"detail"), ("/api/compute/daily",503,"detail"), ("/api/summary/daily",503,"detail")):
                    response = await client.get(path, headers={"X-Admin-Token":"test-only"})
                    assert response.status_code == code, response.text
                    assert set(response.json()) == {key} and secret not in response.text
        frame = pd.DataFrame({key:[1.0,2.0] for key in ("SP500","NASDAQ","Gold","USD_Index")})
        with patch.object(Engine, "connect", forbidden), patch.object(app, "get_market_data", lambda:frame), \
             patch.object(app, "build_overview_snapshot", lambda **kw:{"cards":[]}):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app.app), base_url="http://isolated") as client:
                market = await client.get("/api/market-data", headers={"X-Admin-Token":"test-only"})
                overview = await client.get("/api/overview")
                assert market.status_code == overview.status_code == 200
                assert set(market.json()) == {"latest","sentiment","score"}
                assert overview.json() == {"cards":[]}
        print("6 HTTP dashboard error/success checks passed")
asyncio.run(check())
'''
    result = subprocess.run([sys.executable, "-B", "-c", script], cwd=Path(__file__).resolve().parents[1],
        env=dict(os.environ, ADMIN_TOKEN="test-only", PYTHON_DOTENV_DISABLED="1", DATABASE_URL="sqlite://", PYTHONDONTWRITEBYTECODE="1"),
        capture_output=True, text=True, timeout=90)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "6 HTTP dashboard error/success checks passed" in result.stdout
