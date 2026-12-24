"""Allowlisted diagnostics: never serialize raw provider/SQL exception text."""
from functools import wraps


MESSAGES = {
    "NO_MARKET_DATA": "No valid data fetched for any ticker.",
    "INCOMPLETE_MARKET_DATA": "Missing required market instruments or usable observations.",
    "MISSING_FRED_SERIES": "Missing required FRED series",
    "MISSING_FRED_KEY": "FRED_API_KEY not found. Set it in your environment.",
    "MISSING_FINNHUB_KEY": "FINNHUB_API_KEY is missing from environment.",
    "MISSING_COINGECKO_KEY": "COINGECKO_API_KEY is missing from environment.",
    "INVALID_DATA": "Dashboard dataset validation failed: required dates, fields or numeric values are invalid.",
    "PROVIDER_FAILED": "Dashboard provider retrieval failed; check provider configuration and availability.",
    "INGESTION_FAILED": "Dashboard ingestion failed. No successful data commit was confirmed; inspect stored data before retrying.",
    "INGESTION_AND_LOGGING_FAILED": "Dashboard ingestion failed and failure logging also failed. Inspect database availability before retrying.",
    "LOG_FAILED_AFTER_COMMIT": "Dashboard data was committed, but ingestion-run logging failed. Inspect stored data before retrying; the data was not rolled back.",
    "SESSION_CLEANUP_FAILED": "Dashboard session cleanup failed. Inspect the recorded ingestion outcome before retrying.",
    "OPERATION_FAILED": "Dashboard operation failed. Check provider availability and database configuration.",
}
_MACRO_NAMES = {"CPI", "Unemployment", "Fed_Funds_Rate", "GDP", "DGS2", "DGS10"}


class DashboardDataError(RuntimeError):
    def __init__(self, code, *, fields=()):
        self.code = code if code in MESSAGES else "OPERATION_FAILED"
        self.fields = tuple(name for name in fields if name in _MACRO_NAMES)
        message = MESSAGES[self.code]
        if self.code == "MISSING_FRED_SERIES" and self.fields:
            message += ": " + ", ".join(self.fields)
        super().__init__(message)


def safe_error(exc, *, default="OPERATION_FAILED"):
    # Reconstruct trusted diagnostics rather than trusting arbitrary __str__,
    # request URLs, SQL parameters, headers, connection strings or traceback text.
    if isinstance(exc, DashboardDataError):
        return DashboardDataError(exc.code, fields=exc.fields)
    return DashboardDataError(default)


def provider_boundary(function):
    @wraps(function)
    def wrapped(*args, **kwargs):
        try:
            return function(*args, **kwargs)
        except Exception as exc:
            raise safe_error(exc, default="PROVIDER_FAILED") from None
    return wrapped


def ingestion_boundary(function):
    @wraps(function)
    def wrapped(*args, **kwargs):
        try:
            return function(*args, **kwargs)
        except Exception as exc:
            raise safe_error(exc, default="INGESTION_FAILED") from None
    return wrapped


def rollback_on_failure(function):
    @wraps(function)
    def wrapped(db, *args, **kwargs):
        try:
            return function(db, *args, **kwargs)
        except Exception as exc:
            try:
                db.rollback()
            except Exception:
                pass  # Connection recovery must not expose a second raw error.
            raise safe_error(exc, default="INGESTION_FAILED") from None
    return wrapped
