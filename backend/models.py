from sqlalchemy import BigInteger, CheckConstraint, Identity, Index, JSON
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy import Column, Date, DateTime, Float, Integer, String, Text
from db import Base

class MarketData(Base):
    __tablename__ = "market_data"

    id = Column(Integer, primary_key=True, index=True)
    date = Column(Date, index=True)

    # --- Equities ---
    sp500 = Column(Float)
    nasdaq = Column(Float)
    vgk = Column(Float)
    ewj = Column(Float)
    eem = Column(Float)
    mtum = Column(Float)
    vtv = Column(Float)
    iwf = Column(Float)

    # --- Sector ETFs (NEW) ---
    xly = Column(Float)   # Consumer Discretionary
    xlp = Column(Float)   # Consumer Staples
    xle = Column(Float)   # Energy
    xlf = Column(Float)   # Financials
    xlv = Column(Float)   # Health Care
    xlk = Column(Float)   # Technology
    xli = Column(Float)   # Industrials
    xlb = Column(Float)   # Materials
    xlre = Column(Float)  # Real Estate
    xlc = Column(Float)   # Communication Services

    # --- Bonds / Credit ---
    irx = Column(Float)
    fvx = Column(Float)
    tnx = Column(Float)
    hyg = Column(Float)
    lqd = Column(Float)
    tlt = Column(Float)
    vix = Column(Float)

    # --- Commodities ---
    oil = Column(Float)
    natgas = Column(Float)
    gold = Column(Float)
    silver = Column(Float)
    copper = Column(Float)

    # --- FX ---
    usd_index = Column(Float)
    eurusd = Column(Float)
    gbpusd = Column(Float)
    audusd = Column(Float)
    usdjpy = Column(Float)
    usdchf = Column(Float)
    cew = Column(Float)

    # --- Crypto ---
    bitcoin = Column(Float)
    ethereum = Column(Float)


class MacroData(Base):
    __tablename__ = "macro_data"

    id = Column(Integer, primary_key=True, index=True)
    date = Column(Date, index=True)

    # --- Core Macro Indicators ---
    cpi = Column(Float)               # Inflation (CPIAUCSL)
    unemployment = Column(Float)      # %
    fed_funds_rate = Column(Float)    # %
    gdp = Column(Float)               # Real GDP

    # --- Added U.S. Treasury Yields ---
    two_year_yield = Column(Float)    # DGS2 (%)
    ten_year_yield = Column(Float)    # DGS10 (%)


class MarketState(Base):
    __tablename__ = "market_state"

    id = Column(Integer, primary_key=True, index=True)
    date = Column(Date, unique=True, index=True)
    data = Column(JSON)

class MarketSummary(Base):
    __tablename__ = "market_summary"

    id = Column(Integer, primary_key=True, index=True)
    date = Column(Date, unique=True, index=True)
    summary = Column(JSON) 
class EquityQuote(Base):
    __tablename__ = "equity_quotes"

    id = Column(Integer, primary_key=True, index=True)
    symbol = Column(String)
    timestamp = Column(DateTime, index=True)
    price = Column(Float)
    change = Column(Float)
    percent_change = Column(Float)
    high = Column(Float)
    low = Column(Float)
    open = Column(Float)
    previous_close = Column(Float)
    volume = Column(Float)
    source = Column(String)
    created_at = Column(DateTime)
    updated_at = Column(DateTime)


class CryptoQuote(Base):
    __tablename__ = "crypto_quotes"

    id = Column(Integer, primary_key=True, index=True)
    symbol = Column(String)
    name = Column(String)
    timestamp = Column(DateTime, index=True)
    price = Column(Float)
    market_cap = Column(Float)
    volume_24h = Column(Float)
    change_24h = Column(Float)
    source = Column(String)
    created_at = Column(DateTime)
    updated_at = Column(DateTime)


class IngestionRun(Base):
    __tablename__ = "ingestion_runs"

    id = Column(Integer, primary_key=True, index=True)
    source = Column(String)
    job_name = Column(String)
    started_at = Column(DateTime)
    finished_at = Column(DateTime)
    status = Column(String)
    rows_fetched = Column(Integer)
    rows_written = Column(Integer)
    error_message = Column(Text)
    created_at = Column(DateTime)


class CalculatedMetric(Base):
    __tablename__ = "calculated_metrics"

    id = Column(Integer, primary_key=True, index=True)
    metric_name = Column(String)
    category = Column(String)
    timestamp = Column(DateTime, index=True)
    value = Column(Float)
    window = Column(String)
    source_dependencies = Column(Text)
    calculation_version = Column(String)
    created_at = Column(DateTime)
    updated_at = Column(DateTime)


class SourceObservation(Base):
    """Latest original observation date captured before provider forward filling."""

    __tablename__ = "source_observations"
    metric = Column(String, primary_key=True)
    observed_on = Column(Date, nullable=False)


class ScenarioMarketStateSnapshot(Base):
    """Append-only Ridge state history; PostgreSQL protections require the explicit migration."""

    __tablename__ = "scenario_market_state_snapshots"
    snapshot_id = Column(BigInteger().with_variant(Integer, "sqlite"), Identity(always=True), primary_key=True)
    model_version = Column(Text, nullable=False)
    snapshot_schema_version = Column(Text, nullable=False)
    feature_schema_id = Column(Text, nullable=False)
    sample_date = Column(Date, nullable=False)
    state_cutoff_date = Column(Date, nullable=False)
    information_cutoff_at = Column(DateTime(timezone=True), nullable=False)
    refreshed_at = Column(DateTime(timezone=True), nullable=False)
    snapshot = Column(JSON().with_variant(JSONB, "postgresql"), nullable=False)
    __table_args__ = (
        CheckConstraint("sample_date = state_cutoff_date", name="scenario_state_dates"),
        CheckConstraint("information_cutoff_at <= refreshed_at", name="scenario_state_times"),
        CheckConstraint("length(model_version) > 0 AND length(snapshot_schema_version) > 0 AND length(feature_schema_id) > 0",
                        name="scenario_state_identity"),
        CheckConstraint("COALESCE(jsonb_typeof(snapshot) = 'object' AND jsonb_typeof(snapshot -> 'state_features') = 'object' AND jsonb_typeof(snapshot -> 'sources') = 'object' AND jsonb_typeof(snapshot -> 'warnings') = 'array' AND snapshot ->> 'validation_status' = 'VALID', false)",
                        name="scenario_state_json").ddl_if(dialect="postgresql"),
        CheckConstraint("COALESCE(snapshot ->> 'model_version' = model_version AND snapshot ->> 'snapshot_schema_version' = snapshot_schema_version AND snapshot ->> 'feature_schema_id' = feature_schema_id AND snapshot ->> 'sample_date' = CAST(sample_date AS text) AND snapshot ->> 'state_cutoff_date' = CAST(state_cutoff_date AS text) AND CAST(snapshot ->> 'information_cutoff_at' AS timestamptz) = information_cutoff_at AND CAST(snapshot ->> 'refreshed_at' AS timestamptz) = refreshed_at, false)",
                        name="scenario_state_metadata").ddl_if(dialect="postgresql"),
    )


Index("scenario_state_latest", ScenarioMarketStateSnapshot.model_version,
      ScenarioMarketStateSnapshot.snapshot_schema_version, ScenarioMarketStateSnapshot.feature_schema_id,
      ScenarioMarketStateSnapshot.information_cutoff_at.desc(),
      ScenarioMarketStateSnapshot.refreshed_at.desc(), ScenarioMarketStateSnapshot.snapshot_id.desc())


class RefreshLock(Base):
    """Single-row lock so only one server process runs a refresh at a time."""

    __tablename__ = "refresh_locks"
    name = Column(String, primary_key=True)
    owner = Column(String, nullable=False)
    acquired_at = Column(String, nullable=False)
    expires_at = Column(String, nullable=False)


class RefreshJob(Base):
    """One ingestion-and-summary attempt, including failures that kept the prior snapshot."""

    __tablename__ = "refresh_jobs"
    id = Column(Integer, primary_key=True)
    status = Column(String, nullable=False)
    trigger = Column(String, nullable=False)
    owner = Column(String)
    started_at = Column(String, nullable=False)
    finished_at = Column(String)
    error_message = Column(Text)
    summary_date = Column(String)
    observations_latest = Column(String)
