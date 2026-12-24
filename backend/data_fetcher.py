from datetime import datetime, timezone
import logging

from db import SessionLocal
from providers.coingecko_provider import fetch_crypto_quotes
from providers.finnhub_provider import fetch_equity_quotes
from providers.fred_provider import fetch_macro_data
from providers.yahoo_provider import fetch_market_data
from schemas.source_types import COINGECKO, FINNHUB, FRED, INTERNAL, YAHOO
from services.calculation_service import refresh_calculated_metrics
from services.dashboard_errors import DashboardDataError, ingestion_boundary, safe_error
from services.ingestion_service import (
    ingest_crypto_quotes,
    ingest_equity_quotes,
    ingest_macro_data,
    ingest_market_data,
    record_ingestion_run,
)


def _record_success(**kwargs):
    """Data helpers already committed: a log failure must not claim data rollback."""
    try:
        record_ingestion_run(**kwargs)
    except Exception:
        raise DashboardDataError("LOG_FAILED_AFTER_COMMIT") from None


def _report_failure(db, exc, **kwargs):
    try:
        db.rollback()
    except Exception:
        pass
    error = safe_error(exc, default="INGESTION_FAILED")
    if error.code == "LOG_FAILED_AFTER_COMMIT":
        logging.getLogger(__name__).error(str(error))
        return error  # Never write a false failed/zero-row run after data commit.
    try:
        record_ingestion_run(db=db, status="failed", rows_written=0,
                             error_message=error, **kwargs)
    except Exception:
        error = DashboardDataError("INGESTION_AND_LOGGING_FAILED")
        logging.getLogger(__name__).error(str(error))
    return error


def _rows_received(value):
    try:
        return len(value) if value is not None else 0
    except TypeError:
        return 0  # A malformed provider payload still needs a failed-run record.


def _close_session(db):
    try:
        db.close()
    except Exception:
        error = DashboardDataError("SESSION_CLEANUP_FAILED")
        logging.getLogger(__name__).error(str(error))
        raise error from None


@ingestion_boundary
def get_market_data():
    started_at = datetime.now(timezone.utc).replace(tzinfo=None)
    db = SessionLocal()
    df = None

    try:
        df = fetch_market_data()
        rows_written = ingest_market_data(db, df)
        _record_success(
            db=db,
            source=YAHOO,
            job_name="market_data_refresh",
            started_at=started_at,
            finished_at=datetime.now(timezone.utc).replace(tzinfo=None),
            status="success",
            rows_fetched=len(df),
            rows_written=rows_written,
        )
        return df
    except Exception as exc:
        error = _report_failure(db, exc,
            source=YAHOO,
            job_name="market_data_refresh",
            started_at=started_at,
            finished_at=datetime.now(timezone.utc).replace(tzinfo=None),
            rows_fetched=_rows_received(df),
        )
        raise error from None
    finally:
        _close_session(db)


@ingestion_boundary
def get_macro_data():
    """
    Fetch key macroeconomic indicators from the Federal Reserve (FRED).
    Returns a pandas DataFrame with monthly/quarterly data and saves to DB.
    """
    started_at = datetime.now(timezone.utc).replace(tzinfo=None)
    db = SessionLocal()
    macro_df = None

    try:
        macro_df = fetch_macro_data()
        rows_written = ingest_macro_data(db, macro_df)
        _record_success(
            db=db,
            source=FRED,
            job_name="macro_data_refresh",
            started_at=started_at,
            finished_at=datetime.now(timezone.utc).replace(tzinfo=None),
            status="success",
            rows_fetched=len(macro_df),
            rows_written=rows_written,
        )
        return macro_df
    except Exception as exc:
        error = _report_failure(db, exc,
            source=FRED,
            job_name="macro_data_refresh",
            started_at=started_at,
            finished_at=datetime.now(timezone.utc).replace(tzinfo=None),
            rows_fetched=_rows_received(macro_df),
        )
        raise error from None
    finally:
        _close_session(db)


@ingestion_boundary
def get_crypto_quotes():
    started_at = datetime.now(timezone.utc).replace(tzinfo=None)
    db = SessionLocal()
    rows = None

    try:
        rows = fetch_crypto_quotes()
        rows_written = ingest_crypto_quotes(db, rows)
        _record_success(
            db=db,
            source=COINGECKO,
            job_name="crypto_quotes_refresh",
            started_at=started_at,
            finished_at=datetime.now(timezone.utc).replace(tzinfo=None),
            status="success",
            rows_fetched=len(rows),
            rows_written=rows_written,
        )
        return rows
    except Exception as exc:
        error = _report_failure(db, exc,
            source=COINGECKO,
            job_name="crypto_quotes_refresh",
            started_at=started_at,
            finished_at=datetime.now(timezone.utc).replace(tzinfo=None),
            rows_fetched=_rows_received(rows),
        )
        raise error from None
    finally:
        _close_session(db)


@ingestion_boundary
def get_equity_quotes():
    started_at = datetime.now(timezone.utc).replace(tzinfo=None)
    db = SessionLocal()
    rows = None

    try:
        rows = fetch_equity_quotes()
        rows_written = ingest_equity_quotes(db, rows)
        _record_success(
            db=db,
            source=FINNHUB,
            job_name="equity_quotes_refresh",
            started_at=started_at,
            finished_at=datetime.now(timezone.utc).replace(tzinfo=None),
            status="success",
            rows_fetched=len(rows),
            rows_written=rows_written,
        )
        return rows
    except Exception as exc:
        error = _report_failure(db, exc,
            source=FINNHUB,
            job_name="equity_quotes_refresh",
            started_at=started_at,
            finished_at=datetime.now(timezone.utc).replace(tzinfo=None),
            rows_fetched=_rows_received(rows),
        )
        raise error from None
    finally:
        _close_session(db)


@ingestion_boundary
def get_calculated_metrics():
    started_at = datetime.now(timezone.utc).replace(tzinfo=None)
    db = SessionLocal()
    rows_inspected = 0

    try:
        rows_written, rows_inspected = refresh_calculated_metrics(db)
        _record_success(
            db=db,
            source=INTERNAL,
            job_name="calculated_metrics_refresh",
            started_at=started_at,
            finished_at=datetime.now(timezone.utc).replace(tzinfo=None),
            status="success",
            rows_fetched=rows_inspected,
            rows_written=rows_written,
        )
        return rows_written
    except Exception as exc:
        error = _report_failure(db, exc,
            source=INTERNAL,
            job_name="calculated_metrics_refresh",
            started_at=started_at,
            finished_at=datetime.now(timezone.utc).replace(tzinfo=None),
            rows_fetched=rows_inspected,
        )
        raise error from None
    finally:
        _close_session(db)



if __name__ == "__main__":
    get_market_data()
    get_macro_data()
    get_crypto_quotes()
    get_equity_quotes()
    get_calculated_metrics()

