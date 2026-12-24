"""Ridge v1 Scenario Playground engine adapter.

Loads the trusted bundle from
``scenario_modeling/artifacts/scenario_playground_ridge/v1.0.0`` and maps the
research runtime result into ``ScenarioRunResponse`` for the UI.

Uses one validated stored state per call; never retrieves providers or serves
the bundle's embedded demonstration state.
"""

from __future__ import annotations

from functools import lru_cache
from math import fsum
from pathlib import Path
from typing import Any
from datetime import UTC, datetime
from scenario_modeling.src.current_state_sources import NY
from services.scenario_state_service import get_serving_state

from scenario_modeling.src.scenario_runtime import BundleValidationError, load_scenario_model_bundle

# Repo root is the parent of backend/
_REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_BUNDLE_PATH = (
    _REPO_ROOT
    / "scenario_modeling"
    / "artifacts"
    / "scenario_playground_ridge"
    / "v1.0.0"
)

# API (ScenarioRunRequest) -> model shock contract (MODEL_BUNDLE_HANDOFF.md)
API_TO_MODEL_SHOCKS = {
    "fed_funds_change_bps": "fed_funds_rate_change_bps",
    "cpi_surprise_pct": "cpi_surprise_pct",
    "oil_change_pct": "oil_price_change_pct",
    "gdp_surprise_pct": "gdp_growth_surprise_pct",
    "unemployment_change_pct": "unemployment_change_pct",
    "pmi_change": "pmi_change_points",
    "dxy_change_pct": "dxy_change_pct",
    "vix_change_points": "vix_change_points",
}

API_INPUT_METADATA = {
    "fed_funds_change_bps": ("Fed Funds Rate Change", "basis points"),
    "cpi_surprise_pct": ("CPI Surprise", "percentage points"),
    "oil_change_pct": ("Oil Price Change", "percent"),
    "gdp_surprise_pct": ("GDP Growth Surprise", "percentage points"),
    "unemployment_change_pct": ("Unemployment Change", "percentage points"),
    "pmi_change": ("PMI Change", "index points"),
    "dxy_change_pct": ("DXY Change", "percent"),
    "vix_change_points": ("VIX Change", "index points"),
}

MODEL_RECONCILIATION_TOLERANCE = 1e-9
DISPLAY_RECONCILIATION_TOLERANCE = 0.005000001

ASSET_TARGETS = (
    "sp500",
    "nasdaq",
    "ten_year_yield_bps",
    "dxy",
    "gold",
    "oil",
)

SECTOR_TARGETS = (
    "technology",
    "energy",
    "financials",
    "utilities",
    "healthcare",
    "consumer_discretionary",
)

TARGET_LABELS = {
    "sp500": "S&P 500",
    "nasdaq": "NASDAQ",
    "ten_year_yield_bps": "10Y Yield",
    "dxy": "DXY",
    "gold": "Gold",
    "oil": "Oil",
    "technology": "Technology",
    "energy": "Energy",
    "financials": "Financials",
    "utilities": "Utilities",
    "healthcare": "Healthcare",
    "consumer_discretionary": "Consumer Discretionary",
}

# Map research overall_research_confidence -> API ConfidenceLevel
_RESEARCH_CONFIDENCE_TO_API = {
    "OUTSIDE_HISTORICAL_SUPPORT": "Low",
    "VERY_LOW_RESEARCH_CONFIDENCE": "Low",
    "LOW_RESEARCH_CONFIDENCE_WITH_CONTEXT_WARNINGS": "Low",
    "LOW_RESEARCH_CONFIDENCE": "Low",
}

_API_CONFIDENCE_RANK = {"Low": 0, "Medium": 1, "High": 2}

_VIX_REGIME_LABELS = {
    "low_vix_lt_20": "Low VIX",
    "medium_vix_20_to_30": "Medium VIX",
    "high_vix_gte_30": "High VIX",
}


@lru_cache(maxsize=1)
def _load_runtime(bundle_path: str):
    try:
        return load_scenario_model_bundle(bundle_path)
    except Exception:
        # The hash-checked loader can still fail at the OS/deserialization
        # boundary. Normalize there, not around prediction or state retrieval.
        raise BundleValidationError("Could not load the verified scenario model bundle.") from None


def _round(value: float, digits: int = 2) -> float:
    rounded = round(float(value), digits)
    return 0.0 if rounded == 0.0 else rounded


def map_api_inputs_to_model_shocks(inputs: dict) -> dict[str, float]:
    """Translate ScenarioRunRequest fields into Ridge shock names."""

    shocks: dict[str, float] = {}
    for api_key, model_key in API_TO_MODEL_SHOCKS.items():
        shocks[model_key] = float(inputs.get(api_key, 0.0) or 0.0)
    return shocks


def _incremental_map(targets: dict[str, Any], names: tuple[str, ...]) -> dict[str, float]:
    return {
        name: _round(targets[name]["incremental_scenario_effect"])
        for name in names
    }


def _asset_contribution_map(
    research_result: dict[str, Any],
    submitted_inputs: dict[str, Any],
    displayed_assets: dict[str, float],
) -> dict[str, Any]:
    """Build the public contribution contract from this inference result."""

    explanations = research_result.get("explanations", {}).get("targets", {})
    targets = research_result["targets"]
    result: dict[str, Any] = {}
    for asset in ASSET_TARGETS:
        target_explanation = explanations.get(asset, {})
        rows = {
            str(row.get("contract_input")): row
            for row in target_explanation.get("incremental_contributions", [])
        }
        contributions = []
        for api_key, model_key in API_TO_MODEL_SHOCKS.items():
            if model_key not in rows:
                raise ValueError(
                    f"Model contribution output for {asset} is missing {model_key}."
                )
            label, input_unit = API_INPUT_METADATA[api_key]
            row = rows[model_key]
            contributions.append(
                {
                    "input_key": api_key,
                    "label": label,
                    "submitted_value": float(submitted_inputs.get(api_key, 0.0) or 0.0),
                    "input_unit": input_unit,
                    "contribution": float(row["contribution"]),
                }
            )

        contribution_sum = fsum(row["contribution"] for row in contributions)
        unrounded_total = float(targets[asset]["incremental_scenario_effect"])
        displayed_total = float(displayed_assets[asset])
        reconciliation_error = abs(contribution_sum - unrounded_total)
        display_reconciliation_error = abs(contribution_sum - displayed_total)
        if reconciliation_error > MODEL_RECONCILIATION_TOLERANCE:
            raise ValueError(f"Model contributions do not reconcile for {asset}.")
        if display_reconciliation_error > DISPLAY_RECONCILIATION_TOLERANCE:
            raise ValueError(f"Displayed contributions do not reconcile for {asset}.")

        result[asset] = {
            "unit": str(targets[asset]["unit"]),
            "unrounded_total": unrounded_total,
            "displayed_total": displayed_total,
            "contributions": contributions,
            "contribution_sum": contribution_sum,
            "reconciliation_error": reconciliation_error,
            "reconciliation_tolerance": MODEL_RECONCILIATION_TOLERANCE,
            "display_reconciliation_error": display_reconciliation_error,
            "display_rounding_tolerance": DISPLAY_RECONCILIATION_TOLERANCE,
        }
    return result


def _api_confidence(research_result: dict[str, Any]) -> str:
    """Take the most pessimistic per-target research confidence."""

    per_target = research_result.get("confidence", {}).get("targets", {})
    worst = "High"
    worst_rank = _API_CONFIDENCE_RANK[worst]
    for payload in per_target.values():
        status = payload.get("overall_research_confidence", "")
        mapped = _RESEARCH_CONFIDENCE_TO_API.get(status, "Low")
        rank = _API_CONFIDENCE_RANK[mapped]
        if rank < worst_rank:
            worst = mapped
            worst_rank = rank
    # Ridge v1 evidence is research-only; never claim High.
    if worst == "High":
        return "Medium"
    return worst


def _asset_confidence_map(research_result: dict[str, Any]) -> dict[str, Any]:
    """Select the same-run Ridge diagnostics used by the asset disclosures."""

    targets = research_result["confidence"]["targets"]
    confidence = {}
    for asset in ASSET_TARGETS:
        target = targets[asset]
        confidence[asset] = {
            "overall_research_confidence": target["overall_research_confidence"],
            "walk_forward_mae": target["walk_forward_mae"],
            "walk_forward_rows": target["walk_forward_rows"],
            "input_range": {
                "outside_scenario_inputs": target["input_range"]["outside_scenario_inputs"],
            },
            "state_freshness": target["state_freshness"],
            "warnings": {
                category: [
                    {"code": warning["code"], "message": warning["message"]}
                    for warning in warnings
                ]
                for category, warnings in target["warnings"].items()
            },
        }
    return confidence


def _regime_label(research_result: dict[str, Any]) -> str:
    per_target = research_result.get("confidence", {}).get("targets", {})
    raw = None
    for name in ("sp500", *per_target):
        if name in per_target:
            raw = per_target[name].get("current_vix_regime")
            if raw:
                break
    if not raw:
        return "State regime unavailable"
    return _VIX_REGIME_LABELS.get(str(raw), str(raw).replace("_", " ").title())


def _top_incremental_driver_names(research_result: dict[str, Any], limit: int = 3) -> list[str]:
    explanations = research_result.get("explanations", {}).get("targets", {})
    sp500 = explanations.get("sp500", {})
    top = sp500.get("top_drivers", {})
    drivers: list[tuple[float, str]] = []
    for group in ("incremental_positive", "incremental_negative"):
        for item in top.get(group, []) or []:
            name = str(item.get("feature_name", ""))
            contribution = abs(float(item.get("contribution", 0.0) or 0.0))
            if name:
                drivers.append((contribution, name))
    drivers.sort(key=lambda row: row[0], reverse=True)
    seen: set[str] = set()
    ordered: list[str] = []
    for _, name in drivers:
        if name in seen:
            continue
        seen.add(name)
        ordered.append(name.replace("_", " "))
        if len(ordered) >= limit:
            break
    return ordered


def _state_warnings(research_result: dict[str, Any]) -> list[dict[str, str]]:
    """Deduplicate state-freshness warnings repeated for every target."""

    warnings: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    confidence_targets = research_result.get("confidence", {}).get("targets", {})
    for payload in confidence_targets.values():
        state_warnings = payload.get("warnings", {}).get("state_freshness", [])
        for warning in state_warnings:
            code = str(warning.get("code", "HISTORICAL_STATE_WARNING"))
            message = str(warning.get("message", "The model state is not current."))
            identity = (code, message)
            if identity in seen:
                continue
            seen.add(identity)
            severity = str(warning.get("severity", "medium")).lower()
            if severity not in {"low", "medium", "high"}:
                severity = "medium"
            warnings.append({"code": code, "severity": severity, "message": message})
    return warnings


def _calculation_details(
    research_result: dict[str, Any],
    submitted_inputs: dict[str, Any],
) -> dict[str, Any]:
    """Build the public, auditable calculation contract from runtime output."""

    context = research_result.get("context", {})
    bundle = research_result.get("bundle", {})
    targets = research_result["targets"]
    input_details = {}
    for key, (label, unit) in API_INPUT_METADATA.items():
        input_details[key] = {
            "label": label,
            "value": float(submitted_inputs.get(key, 0.0) or 0.0),
            "unit": unit,
        }
    target_details = {}
    for key in (*ASSET_TARGETS, *SECTOR_TARGETS):
        target = targets[key]
        target_details[key] = {
            "label": TARGET_LABELS[key],
            "unit": str(target["unit"]),
            "baseline_prediction": float(target["baseline_prediction"]),
            "scenario_prediction": float(target["scenario_prediction"]),
            "difference": float(target["incremental_scenario_effect"]),
        }
    return {
        "model_version": str(bundle.get("model_version", "unknown")),
        "bundle_version": str(bundle.get("bundle_version", "unknown")),
        "baseline_date": str(context["sample_date"]),
        "horizon_trading_days": int(research_result.get("horizon_trading_days", 21)),
        "submitted_inputs": input_details,
        "targets": target_details,
    }


def adapt_research_result(research_result: dict[str, Any], state_metadata: dict[str, Any], submitted_inputs: dict[str, Any]) -> dict[str, Any]:
    """Map Ridge runtime output to ScenarioRunResponse fields."""

    targets = research_result["targets"]
    assets = _incremental_map(targets, ASSET_TARGETS)
    sectors = _incremental_map(targets, SECTOR_TARGETS)
    confidence = _api_confidence(research_result)
    regime = _regime_label(research_result)

    context = research_result.get("context", {})
    sample_date = context["sample_date"]
    horizon = research_result.get("horizon_trading_days", 21)
    sp500 = assets["sp500"]
    neutral = all(value == 0 for value in research_result["scenario_shocks"].values())
    if neutral:
        summary = (
            "No shocks applied. Results match baseline. Zero means no additional "
            "impact, not a prediction that markets will stay flat."
        )
    elif sp500 == 0:
        summary = (
            f"Against the stored {sample_date} market state, the S&P 500 incremental "
            f"{horizon}-trading-day effect rounds to 0.00%; shocks were applied."
        )
    else:
        direction = "higher" if sp500 > 0 else "lower"
        summary = (
            f"Against the stored {sample_date} market state, Ridge projects "
            f"equities {direction} ({sp500:+.2f}% S&P 500 incremental "
            f"{horizon}-trading-day effect)."
        )

    drivers = _top_incremental_driver_names(research_result)
    if drivers:
        driver_text = ", ".join(drivers[:-1])
        if len(drivers) > 1:
            driver_text = f"{driver_text}, and {drivers[-1]}"
        else:
            driver_text = drivers[0]
        driver_clause = f" Top incremental S&P 500 drivers: {driver_text}."
    else:
        driver_clause = " Macro shocks are near neutral relative to the stored state."

    global_warning = research_result.get("global_warning") or (
        "Research only. Ridge outputs are predictive associations, not causal effects."
    )
    explanation = (
        f"Evaluated using validated state dated {sample_date}, "
        f"information cutoff {state_metadata['information_cutoff_at']}.{driver_clause} {global_warning}"
    )

    return {
        "context": {
            "baseline_date": sample_date,
            "horizon_trading_days": horizon,
            "effect_type": "incremental_vs_baseline",
            "neutral_inputs": neutral,
        },
        "calculation_details": _calculation_details(
            research_result,
            submitted_inputs,
        ),
        "warnings": _state_warnings(research_result),
        "summary": summary,
        "regime": regime,
        "confidence": confidence,
        "asset_deltas": assets,
        "asset_confidence": _asset_confidence_map(research_result),
        "asset_contributions": _asset_contribution_map(
            research_result,
            submitted_inputs,
            assets,
        ),
        "sector_impacts": sectors,
        "explanation": explanation,
        "state": state_metadata,
        "projections": {
            name: {
                "baseline_prediction":t["baseline_prediction"],
                "scenario_prediction":t["scenario_prediction"],
                "incremental_scenario_effect":t["incremental_scenario_effect"],
                "unit":t["unit"],
                "confidence":research_result["confidence"]["targets"][name],
                "model":{key:t[key] for key in ("model_name","model_family","selected_alpha",
                         "confidence_classification","step13_evaluation_classification",
                         "naive_benchmark_substituted","causal_effect_claimed","production_ready")},
                "warnings": {
                    "model":research_result["confidence"]["targets"][name]["warnings"],
                    "prediction_range":t["prediction_range_warnings"],
                    "applicable":t["applicable_warnings"],
                    "known_limitations":t["known_limitations"],
                    "research_warning":t["warning"],
                },
                "drivers":research_result["explanations"]["targets"][name]["top_drivers"],
            } for name,t in targets.items()
        },
    }


class RidgeScenarioEngine:
    """ScenarioEngine backed by Scenario Playground Ridge v1.0.0."""

    def __init__(self, bundle_path: str | Path | None = None, *, state_loader=None, clock=None) -> None:
        self.bundle_path = str(Path(bundle_path or DEFAULT_BUNDLE_PATH).resolve())
        self.state_loader = state_loader or get_serving_state
        self.clock = clock or (lambda:datetime.now(UTC))

    def predict(self, inputs: dict) -> dict:
        runtime = _load_runtime(self.bundle_path)
        shocks = map_api_inputs_to_model_shocks(inputs)
        now = self.clock()
        snapshot,metadata = self.state_loader(now=now)
        research_result = runtime.predict(
            shocks, current_state=snapshot["state_features"],
            state_sample_date=snapshot["sample_date"],state_cutoff_date=snapshot["state_cutoff_date"],
            diagnostic_as_of_date=now.astimezone(NY).date())
        return adapt_research_result(research_result, metadata, inputs)
