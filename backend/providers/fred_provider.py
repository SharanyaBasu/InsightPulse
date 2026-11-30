"""FRED provider for macroeconomic data fetch and cleaning."""
import time

import os

import pandas as pd
from dotenv import load_dotenv
from fredapi import Fred
from services.dashboard_errors import DashboardDataError, provider_boundary
from services.ingestion_validation import numeric_observations, validate_macro_frame


@provider_boundary
def fetch_macro_data():
    """
    Fetch key macroeconomic indicators from the Federal Reserve (FRED).
    Returns a pandas DataFrame with monthly/quarterly data.
    """
    load_dotenv()  # loads .env variables
    FRED_API_KEY = os.getenv("FRED_API_KEY")

    if not FRED_API_KEY:
        raise DashboardDataError("MISSING_FRED_KEY")

    fred = Fred(api_key=FRED_API_KEY)

    # --- Add DGS2 and DGS10 for yields ---
    series = {
        "CPI": "CPIAUCSL",
        "Unemployment": "UNRATE",
        "Fed_Funds_Rate": "FEDFUNDS",
        "GDP": "GDPC1",
        "DGS2": "DGS2",
        "DGS10": "DGS10",
    }

    data = {}
    for name, code in series.items():
        try:
            df = numeric_observations(fred.get_series(code))
            if df.dropna().empty:
                raise DashboardDataError("INVALID_DATA")
            data[name] = df
            print(f"Loaded macro: {name}")
            time.sleep(0.5)
        except Exception:
            print(f"Error loading {name}: upstream response unavailable or invalid")

    missing = [name for name in series if name not in data]
    if missing:
        raise DashboardDataError("MISSING_FRED_SERIES", fields=missing)

    macro_df = pd.DataFrame(data)
    macro_df.index = pd.to_datetime(macro_df.index)

    # Convert yields to float and forward fill missing business days.
    macro_df["DGS2"] = pd.to_numeric(macro_df["DGS2"], errors="coerce")
    macro_df["DGS10"] = pd.to_numeric(macro_df["DGS10"], errors="coerce")

    source_dates = {
        name: values.dropna().index.max().date().isoformat()
        for name, values in data.items() if not values.dropna().empty
    }
    macro_df = macro_df.sort_index().ffill().dropna()
    macro_df.attrs["observation_dates"] = source_dates

    return validate_macro_frame(macro_df)
