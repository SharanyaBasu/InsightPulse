"""The existing fixed dashboard replacement contract, not the ML contract."""
from datetime import date
import math

import pandas as pd
import numpy as np

from services.dashboard_errors import DashboardDataError


# Every configured Yahoo instrument has a corresponding persisted market field.
# Nullable SQL columns support old rows; they do not authorize silent instrument
# loss during a full replacement. Quote-provider optional fields remain separate.
MARKET_COLUMNS = (
    "SP500", "NASDAQ", "VGK", "EWJ", "EEM", "MTUM", "VTV", "IWF",
    "XLY", "XLP", "XLE", "XLF", "XLV", "XLK", "XLI", "XLB", "XLRE", "XLC",
    "IRX", "FVX", "TNX", "HYG", "LQD", "TLT", "VIX", "Oil", "NatGas", "Gold",
    "Silver", "Copper", "USD_Index", "EURUSD", "GBPUSD", "AUDUSD", "USDJPY",
    "USDCHF", "CEW", "Bitcoin", "Ethereum",
)
MACRO_COLUMNS = ("CPI", "Unemployment", "Fed_Funds_Rate", "GDP", "DGS2", "DGS10")


def numeric_observations(series):
    """Allow genuine gaps before alignment, not malformed values or infinity."""
    try:
        if not isinstance(series, pd.Series) or series.index.has_duplicates:
            raise ValueError()
        if series.map(lambda value: isinstance(value, (bool, np.bool_))).any():
            raise ValueError()
        values = pd.to_numeric(series, errors="raise")
        if not values.dropna().map(lambda value: math.isfinite(float(value))).all():
            raise ValueError()
        return values
    except Exception:
        raise DashboardDataError("INVALID_DATA") from None


def validate_frame(frame, columns, *, minimum_rows=1):
    try:
        if (not isinstance(frame, pd.DataFrame) or len(frame) < minimum_rows
                or not frame.columns.is_unique or not set(columns) <= set(frame.columns)
                or not isinstance(frame.index, pd.DatetimeIndex) or frame.index.hasnans
                or frame.index.normalize().has_duplicates):
            raise ValueError()
        candidate = frame.copy()
        for column in columns:
            candidate[column] = numeric_observations(candidate[column])
            if candidate[column].isna().any():
                raise ValueError()
        return candidate
    except Exception:
        raise DashboardDataError("INVALID_DATA") from None


def validate_market_frame(frame):
    # /api/market-data uses both latest and previous observations. Do not invent
    # a statistical completeness threshold or require 252 days at this boundary.
    return validate_frame(frame, MARKET_COLUMNS, minimum_rows=2)


def validate_macro_frame(frame):
    candidate = validate_frame(frame, MACRO_COLUMNS)
    try:
        observations = candidate.attrs.get("observation_dates", {})
        if not isinstance(observations, dict) or not set(observations) <= set(MACRO_COLUMNS):
            raise ValueError()
        # Metadata may be partial or absent for legacy callers. Do not invent
        # observation dates from the forward-filled row dates.
        for value in observations.values():
            date.fromisoformat(value)
    except Exception:
        raise DashboardDataError("INVALID_DATA") from None
    return candidate
