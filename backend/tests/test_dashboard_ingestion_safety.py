"""Dashboard replacement tests use only synthetic frames and in-memory SQLite."""
from datetime import date, datetime
from unittest.mock import Mock

import numpy as np
import pandas as pd
import pytest
from sqlalchemy import create_engine, event, func, select
from sqlalchemy.orm import sessionmaker

import data_fetcher
from models import CryptoQuote, EquityQuote, IngestionRun, MacroData, MarketData, SourceObservation
from providers import fred_provider, yahoo_provider
from services import ingestion_service as ingest
from services.dashboard_errors import DashboardDataError
from services.ingestion_validation import MACRO_COLUMNS, MARKET_COLUMNS


def frame(columns, rows=8):
    return pd.DataFrame({key: [float(i + 1) for i in range(rows)] for key in columns},
                        index=pd.date_range("2026-01-01", periods=rows))


@pytest.fixture
def database():
    engine = create_engine("sqlite://")
    for model in (MarketData, MacroData, SourceObservation, IngestionRun, CryptoQuote, EquityQuote):
        model.__table__.create(engine)
    factory = sessionmaker(bind=engine)
    with factory.begin() as db:
        db.add(MarketData(date=date(2020, 1, 1), sp500=99.0))
        db.add(MacroData(date=date(2020, 1, 1), cpi=88.0))
        db.add(SourceObservation(metric="CPI", observed_on=date(2019, 12, 1)))
    yield engine, factory
    engine.dispose()


def assert_originals(factory):
    with factory() as db:
        market = db.execute(select(MarketData)).scalar_one()
        macro = db.execute(select(MacroData)).scalar_one()
        assert market.date == macro.date == date(2020, 1, 1)
        assert market.sp500 == 99.0 and macro.cpi == 88.0
        assert db.get(SourceObservation, "CPI").observed_on == date(2019, 12, 1)


def test_complete_market_replacement_preserves_all_39_instruments(database):
    _, factory = database
    candidate = frame(MARKET_COLUMNS)
    with factory() as db:
        assert ingest.ingest_market_data(db, candidate) == 8
    with factory() as db:
        rows = db.query(MarketData).order_by(MarketData.date).all()
        assert len(rows) == 8 and rows[0].date == date(2026, 1, 1)
        fields = set(MarketData.__table__.columns.keys()) - {"id", "date"}
        assert len(fields) == len(MARKET_COLUMNS) == 39
        assert all(getattr(rows[-1], field) == 8.0 for field in fields)


def test_complete_macro_replacement_and_metadata(database):
    _, factory = database
    candidate = frame(MACRO_COLUMNS)
    candidate.attrs["observation_dates"] = {"CPI": "2025-12-01", "DGS10": "2026-01-08"}
    with factory() as db:
        assert ingest.ingest_macro_data(db, candidate) == 8
    with factory() as db:
        assert db.scalar(select(func.count()).select_from(MacroData)) == 8
        assert db.get(SourceObservation, "CPI").observed_on == date(2025, 12, 1)
        assert db.get(SourceObservation, "DGS10").observed_on == date(2026, 1, 8)
        assert len(db.query(SourceObservation).all()) == 2


@pytest.mark.parametrize("kind", ["market", "macro"])
@pytest.mark.parametrize("problem", ["empty", "missing_column", "nan", "inf", "negative_inf", "text", "bool", "duplicate_day", "missing_date"])
def test_invalid_payload_never_deletes_existing_data(database, kind, problem):
    engine, factory = database
    columns = MARKET_COLUMNS if kind == "market" else MACRO_COLUMNS
    candidate = frame(columns).astype(object)
    if problem == "empty": candidate = candidate.iloc[:0]
    elif problem == "missing_column": candidate = candidate.drop(columns=[columns[-1]])
    elif problem == "duplicate_day": candidate.index = [candidate.index[0]] * len(candidate)
    elif problem == "missing_date": candidate.index = pd.DatetimeIndex([pd.NaT] * len(candidate))
    else:
        candidate.iloc[0, 0] = {"nan": np.nan, "inf": np.inf, "negative_inf": -np.inf,
                                 "text": "malformed", "bool": True}[problem]
    statements = []
    def capture(conn, cursor, sql, params, context, many):
        statements.append(sql.upper())
    event.listen(engine, "before_cursor_execute", capture)
    try:
        with factory() as db, pytest.raises(DashboardDataError):
            (ingest.ingest_market_data if kind == "market" else ingest.ingest_macro_data)(db, candidate)
        assert not any("DELETE FROM" in sql or "CREATE TABLE" in sql for sql in statements)
    finally:
        event.remove(engine, "before_cursor_execute", capture)
    assert_originals(factory)


@pytest.mark.parametrize("kind", ["market", "macro"])
def test_second_insert_failure_rolls_back_whole_replacement(database, kind):
    engine, factory = database
    model = MarketData if kind == "market" else MacroData
    def fail(mapper, connection, target):
        if target.date == date(2026, 1, 2):
            raise RuntimeError("synthetic credential-bearing insert failure")
    event.listen(model, "before_insert", fail)
    try:
        with factory() as db, pytest.raises(DashboardDataError):
            candidate = frame(MARKET_COLUMNS if kind == "market" else MACRO_COLUMNS)
            candidate.attrs["observation_dates"] = {"CPI": "2025-12-01"}
            (ingest.ingest_market_data if kind == "market" else ingest.ingest_macro_data)(db, candidate)
    finally:
        event.remove(model, "before_insert", fail)
    assert_originals(factory)


def test_macro_metadata_validated_before_delete_or_ddl(database):
    _, factory = database
    candidate = frame(MACRO_COLUMNS)
    candidate.attrs["observation_dates"] = {"CPI": "not-a-date"}
    with factory() as db, pytest.raises(DashboardDataError):
        ingest.ingest_macro_data(db, candidate)
    assert_originals(factory)


@pytest.mark.parametrize("kind", ["market", "macro"])
def test_commit_failure_rolls_back_uncommitted_replacement(database, monkeypatch, kind):
    _, factory = database
    with factory() as db:
        monkeypatch.setattr(db, "commit", Mock(side_effect=RuntimeError("private database URL")))
        with pytest.raises(DashboardDataError) as error:
            (ingest.ingest_market_data if kind == "market" else ingest.ingest_macro_data)(
                db, frame(MARKET_COLUMNS if kind == "market" else MACRO_COLUMNS))
        assert "private" not in str(error.value)
    assert_originals(factory)


@pytest.mark.parametrize("missing", ["^GSPC", "CEW", "XLK"])
def test_yahoo_rejects_missing_instrument_but_keeps_success_contract(monkeypatch, missing):
    def download(symbol, **kwargs):
        assert kwargs["interval"] == "1d"
        return pd.DataFrame() if symbol == missing else pd.DataFrame({"Close": [1.0] * 8}, index=pd.date_range("2026-01-01", periods=8))
    monkeypatch.setattr(yahoo_provider, "download_history", download)
    with pytest.raises(DashboardDataError, match="Missing required market instruments"):
        yahoo_provider.fetch_market_data()


@pytest.mark.parametrize("bad", [pd.Series(dtype=float), pd.Series([np.nan]), pd.Series([np.inf]), pd.Series(["invalid"])])
def test_fred_rejects_empty_or_unusable_required_series(monkeypatch, bad):
    monkeypatch.setenv("FRED_API_KEY", "synthetic")
    def series(code):
        return bad if code == "CPIAUCSL" else pd.Series([1.0], index=pd.to_datetime(["2026-01-01"]))
    monkeypatch.setattr(fred_provider, "Fred", lambda **kw: Mock(get_series=series))
    monkeypatch.setattr(fred_provider.time, "sleep", lambda _: None)
    with pytest.raises(DashboardDataError, match="Missing required FRED series: CPI"):
        fred_provider.fetch_macro_data()


def test_sparse_fred_gaps_still_forward_fill_and_preserve_original_dates(monkeypatch):
    monkeypatch.setenv("FRED_API_KEY", "synthetic")
    def series(code):
        return pd.Series([300.0, np.nan] if code == "CPIAUCSL" else [1.0, 2.0],
                         index=pd.to_datetime(["2026-01-01", "2026-02-01"]))
    monkeypatch.setattr(fred_provider, "Fred", lambda **kw: Mock(get_series=series))
    monkeypatch.setattr(fred_provider.time, "sleep", lambda _: None)
    result = fred_provider.fetch_macro_data()
    assert result.iloc[-1]["CPI"] == 300.0 and result.attrs["observation_dates"]["CPI"] == "2026-01-01"


def test_market_common_date_alignment_and_numeric_conventions_preserved(monkeypatch):
    def download(symbol, **kwargs):
        dates = pd.date_range("2026-01-01", periods=9)
        values = [-1.0, 0.0] + [1.0] * 7
        if symbol == "VGK": values[-1] = np.nan
        return pd.DataFrame({"Close": values}, index=dates)
    monkeypatch.setattr(yahoo_provider, "download_history", download)
    result = yahoo_provider.fetch_market_data()
    assert result.shape == (8, 39) and result.iloc[0]["Oil"] == -1 and result.iloc[1]["Oil"] == 0


def test_nullable_quote_fields_remain_optional(database):
    _, factory = database
    equity = dict(symbol="SPY", timestamp=datetime(2026, 1, 1), price=10.0,
                  change=0.0, percent_change=None, high=None, low=None, open=None,
                  previous_close=None, volume=None, source="finnhub")
    crypto = dict(symbol="BTC", name="Bitcoin", timestamp=datetime(2026, 1, 1), price=10.0,
                  market_cap=None, volume_24h=None, change_24h=0.0, source="coingecko")
    with factory() as db:
        assert ingest.ingest_equity_quotes(db, [equity]) == 1
        assert ingest.ingest_crypto_quotes(db, [crypto]) == 1
    with factory() as db:
        assert db.query(EquityQuote).one().volume is None
        assert db.query(CryptoQuote).one().market_cap is None


@pytest.mark.parametrize("value", [None, np.nan, "1.25", 0.0, -1.0])
def test_existing_scalar_missing_and_numeric_conventions(value):
    result = ingest._to_native_scalar(value)
    assert result is None if pd.isna(value) else result == float(value)


@pytest.mark.parametrize("value", [np.inf, -np.inf])
def test_infinite_quote_values_cannot_be_persisted(value):
    with pytest.raises(DashboardDataError):
        ingest._to_native_scalar(value)


@pytest.mark.parametrize("function,fetch,columns", [
    ("get_market_data", "fetch_market_data", MARKET_COLUMNS),
    ("get_macro_data", "fetch_macro_data", MACRO_COLUMNS),
])
def test_post_commit_logging_failure_never_claims_failed_zero_row_ingestion(database, monkeypatch, caplog, function, fetch, columns):
    _, factory = database
    session = factory()
    close = Mock(wraps=session.close)
    monkeypatch.setattr(session, "close", close)
    monkeypatch.setattr(data_fetcher, "SessionLocal", lambda: session)
    monkeypatch.setattr(data_fetcher, fetch, lambda: frame(columns))
    log = Mock(side_effect=RuntimeError("private logging connection string"))
    monkeypatch.setattr(data_fetcher, "record_ingestion_run", log)
    with pytest.raises(DashboardDataError, match="data was committed") as error:
        getattr(data_fetcher, function)()
    assert error.value.code == "LOG_FAILED_AFTER_COMMIT"
    log.assert_called_once()
    close.assert_called_once()
    assert "private logging" not in caplog.text
    with factory() as db:
        model = MarketData if columns == MARKET_COLUMNS else MacroData
        assert db.scalar(select(func.count()).select_from(model)) == 8
        assert db.scalar(select(func.count()).select_from(IngestionRun)) == 0


def test_successful_ingestion_logs_actual_row_count_and_closes_session(database, monkeypatch):
    _, factory = database
    session = factory()
    close = Mock(wraps=session.close)
    monkeypatch.setattr(session, "close", close)
    monkeypatch.setattr(data_fetcher, "SessionLocal", lambda: session)
    candidate = frame(MARKET_COLUMNS)
    monkeypatch.setattr(data_fetcher, "fetch_market_data", lambda: candidate)
    assert data_fetcher.get_market_data() is candidate
    close.assert_called_once()
    with factory() as db:
        run = db.query(IngestionRun).one()
        assert run.status == "success" and run.rows_fetched == run.rows_written == 8
        assert run.error_message is None


def test_session_cleanup_failure_does_not_claim_committed_data_was_rolled_back(database, monkeypatch):
    _, factory = database
    session = factory()
    real_close = session.close
    monkeypatch.setattr(session, "close", Mock(side_effect=RuntimeError("private credentials")))
    monkeypatch.setattr(data_fetcher, "SessionLocal", lambda: session)
    monkeypatch.setattr(data_fetcher, "fetch_market_data", lambda: frame(MARKET_COLUMNS))
    try:
        with pytest.raises(DashboardDataError) as error:
            data_fetcher.get_market_data()
        assert error.value.code == "SESSION_CLEANUP_FAILED"
        assert "private credentials" not in str(error.value)
    finally:
        real_close()
    with factory() as db:
        assert db.query(IngestionRun).one().status == "success"
        assert db.scalar(select(func.count()).select_from(MarketData)) == 8
