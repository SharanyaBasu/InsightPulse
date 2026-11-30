"""
Scenario Playground API contract.

Endpoint: POST /api/scenario/run

This module is the source of truth for request/response shapes used by the
Scenario Playground UI (summary strip, regime/confidence, delta cards,
sector heatmap, explanation).

Note: GET /api/scenario is a separate live day-over-day market snapshot and
must NOT be used for playground simulation.
"""

from typing import Literal, Any

from pydantic import BaseModel, Field, model_validator


# ---------------------------------------------------------------------------
# Request
# ---------------------------------------------------------------------------

class ScenarioRunRequest(BaseModel):
    """Macro shocks submitted by the Scenario Playground input panel."""

    @model_validator(mode="before")
    @classmethod
    def reject_legacy_vix_units(cls, values):
        """Reject ambiguous legacy percent inputs rather than silently ignoring them."""
        if isinstance(values, dict) and "vix_change_pct" in values:
            raise ValueError(
                "vix_change_pct is no longer supported. Submit vix_change_points "
                "in index points: VIX 20 to 25 means +5, not +25%."
            )
        return values

    fed_funds_change_bps: float = Field(
        0,
        ge=-100,
        le=100,
        description="Fed funds rate change in basis points.",
        examples=[-50],
    )
    cpi_surprise_pct: float = Field(
        0,
        ge=-2,
        le=2,
        description="CPI / inflation surprise in percentage points.",
        examples=[-0.2],
    )
    oil_change_pct: float = Field(
        0,
        ge=-30,
        le=30,
        description="Oil price percent change.",
        examples=[5],
    )
    gdp_surprise_pct: float = Field(
        0,
        ge=-5,
        le=5,
        description="GDP growth surprise in percentage points.",
        examples=[-0.5],
    )
    unemployment_change_pct: float = Field(
        0,
        ge=-2,
        le=2,
        description="Unemployment rate change in percentage points.",
        examples=[0.2],
    )
    pmi_change: float = Field(
        0,
        ge=-10,
        le=10,
        description="PMI change in index points.",
        examples=[-3],
    )
    dxy_change_pct: float = Field(
        0,
        ge=-10,
        le=10,
        description="DXY / USD percent change.",
        examples=[1],
    )
    vix_change_points: float = Field(
        0,
        ge=-50,
        le=100,
        description="VIX change in index points (20 to 25 means +5 points).",
        examples=[10],
    )

    model_config = {
        "extra": "forbid",
        "strict": True,
        "allow_inf_nan": False,
        "json_schema_extra": {
            "examples": [
                {
                    "fed_funds_change_bps": -50,
                    "cpi_surprise_pct": -0.2,
                    "oil_change_pct": 5,
                    "gdp_surprise_pct": -0.5,
                    "unemployment_change_pct": 0.2,
                    "pmi_change": -3,
                    "dxy_change_pct": 1,
                    "vix_change_points": 10,
                }
            ]
        }
    }


# ---------------------------------------------------------------------------
# Response
# ---------------------------------------------------------------------------

ConfidenceLevel = Literal["Low", "Medium", "High"]


class AssetProjections(BaseModel):
    """Projected asset impacts for ScenarioDeltaCards.

    Percent fields are percent changes. `ten_year_yield_bps` is basis points.
    """

    sp500: float = Field(..., description="S&P 500 projected % change.")
    nasdaq: float = Field(..., description="NASDAQ projected % change.")
    ten_year_yield_bps: float = Field(..., description="US 10Y yield change in bps.")
    dxy: float = Field(..., description="Dollar index projected % change.")
    gold: float = Field(..., description="Gold projected % change.")
    oil: float = Field(..., description="Oil projected % change.")


class SectorProjections(BaseModel):
    """Projected sector % impacts for SectorHeatmap."""

    technology: float
    energy: float
    financials: float
    utilities: float
    healthcare: float
    consumer_discretionary: float


class ScenarioContext(BaseModel):
    """Baseline and horizon attached to the model result, not the current clock."""

    baseline_date: str
    horizon_trading_days: int = Field(gt=0)
    effect_type: Literal["incremental_vs_baseline"]
    neutral_inputs: bool


class TargetProjection(BaseModel):
    baseline_prediction: float = Field(allow_inf_nan=False)
    scenario_prediction: float = Field(allow_inf_nan=False)
    incremental_scenario_effect: float = Field(allow_inf_nan=False)
    unit: Literal["percent","basis_points"]
    confidence: dict[str, Any]
    model: dict[str, Any]
    warnings: dict[str, Any]
    drivers: dict[str, Any]


class SnapshotMetadata(BaseModel):
    snapshot_id: int
    model_version: str
    snapshot_schema_version: str
    feature_schema_id: str
    sample_date: str
    state_cutoff_date: str
    information_cutoff_at: str
    refreshed_at: str
    serving_age_seconds: float = Field(ge=0,allow_inf_nan=False)
    completed_session_lag: int = Field(ge=0)
    latest_completed_session_date: str
    max_session_lag: int
    max_age_days: int
    warnings: list[dict[str, Any]]


class ScenarioRunResponse(BaseModel):
    """Simulation result consumed by ScenarioPage result panels."""

    context: ScenarioContext | None = None
    state: SnapshotMetadata
    projections: dict[str, TargetProjection]

    @model_validator(mode="after")
    def require_all_targets(self):
        expected={"sp500","nasdaq","ten_year_yield_bps","dxy","gold","oil",
                  "technology","energy","financials","utilities","healthcare","consumer_discretionary"}
        if set(self.projections)!=expected:
            raise ValueError("All twelve target projections are required")
        return self

    summary: str = Field(
        ...,
        description="One-sentence interpretation of the scenario.",
    )
    regime: str = Field(
        ...,
        description="Named macro regime label for this scenario.",
        examples=["Liquidity Stress"],
    )
    confidence: ConfidenceLevel = Field(
        ...,
        description="Confidence in the regime / projection call.",
    )
    asset_deltas: AssetProjections = Field(
        ...,
        description="Projected asset impacts (maps to delta cards).",
    )
    sector_impacts: SectorProjections = Field(
        ...,
        description="Projected sector impacts (maps to heatmap).",
    )
    explanation: str = Field(
        ...,
        description="Short paragraph explaining the drivers.",
    )

    model_config = {"allow_inf_nan": False}
