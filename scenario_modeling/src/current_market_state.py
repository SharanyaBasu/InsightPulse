"""Offline-compatible state construction for Ridge v1; no storage or serving policy."""
from __future__ import annotations

from datetime import UTC, datetime
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory, gettempdir
from typing import Any

import pandas as pd

from .current_state_sources import (CPI_DEGRADED, FIELDS, GDP, NY, YAHOO, MarketStateRefreshError,
                                    TerminalMarketObservationUnavailable, day, fetch_state_inputs,
                                    instant, resolve_schedule)
from .config import DATA_ROOT, PROJECT_ROOT
from .feature_sources import months_before_start
from .state_features import STATE_FEATURE_NAMES, build_state_for_cutoffs

STATE_KEYS = tuple(k for k in STATE_FEATURE_NAMES if k != "oil_volatility_20d_annualized_pct")
SCHEMA = "scenario-58-feature-v1-sha256:e35317ca4566730c59d6447193901da98cb3fd2fa0a3c5d87b2a4942b2da4f61"
IDENTITY = dict(snapshot_schema_version="scenario-market-state-v1",
                model_version="scenario-playground-ridge-v1.0.0", feature_schema_id=SCHEMA)
TOP_KEYS = set(IDENTITY) | {"sample_date", "state_cutoff_date", "information_cutoff_at",
                            "refreshed_at", "state_features", "sources", "validation_status", "warnings"}
SESSION_FALLBACK = "PREVIOUS_SESSION_TERMINAL_OBSERVATION_UNAVAILABLE"
GDP_CORRECTION = dict(source=GDP, code="WORKBOOK_RELEASE_DATE_CORRECTED",
                      message="Quarter-end placeholder rejected; advance-release date independently corroborated.")


def _require(condition, message):
    if not condition:
        raise ValueError(message)


def _cpi_warning(record):
    month = record["calculations"]["cpi_yoy_pct"]["observation_period"][:7]
    return dict(source="ALFRED:CPIAUCSL", code=CPI_DEGRADED,
                message=f"Latest initial vintage lacks the year-earlier CPI index. CPI YoY and "
                        f"the real-rate proxy use {month} inflation, one release earlier.")


def _session_warning(key, evidence):
    return dict(source=key, code=SESSION_FALLBACK,
                message=f"Yahoo did not publish {FIELDS[key]} for {evidence['unavailable_observation_period']}. "
                        "The entire state was rebuilt one completed equity session earlier.")


def _check_session_fallback(sources, warnings, selected, refreshed):
    evidence = [(key, record["session_fallback"]) for key, record in sources.items()
                if "session_fallback" in record]
    reported = [w for w in warnings if w["code"] == SESSION_FALLBACK]
    if not evidence:
        _require(not reported, "Fallback warning without provenance")
        return
    _require(len(evidence) == 1, "Expected a single terminal observation")
    key, info = evidence[0]
    _require(key in YAHOO and set(info) == {"invoked_at", "latest_completed_cutoff_at",
             "unavailable_observation_period", "provider_evidence", "session_distance"}
             and type(info["session_distance"]) is int and info["session_distance"] == 1
             and info["provider_evidence"] == "YAHOO_CHART_DAILY_EXPLICIT_NULL", "Invalid fallback evidence")
    invoked, latest = instant(info["invoked_at"]), instant(info["latest_completed_cutoff_at"])
    from .current_state_timing import _calendar, _quote_rule
    start = (pd.Timestamp(selected.astimezone(NY).date()) - pd.Timedelta(days=525)).date()
    end = invoked.astimezone(NY).date()
    equity = _calendar("NYSE", start, end)
    _require(list(equity[equity <= invoked].iloc[-2:]) == [selected, latest]
             and invoked <= refreshed and all(invoked <= instant(r["retrieved_at"]) for r in sources.values()),
             "Fallback not one completed session earlier or inaccurate retrieval time")
    latest_period = _quote_rule(key, equity, latest, start, end)["expected_period"]
    _require(info["unavailable_observation_period"] == latest_period
             and reported == [_session_warning(key, info)], "Invalid fallback observation or warning")
    for source, record in sources.items():
        if source.startswith("FRED:"):
            _require(record.get("fred_archived_metadata_verified") is True
                     and day(record["fred_realtime_date"]) <= selected.astimezone(NY).date()
                     and instant(record["fred_latest_update_at"]) <= instant(record["eligible_at"]),
                     "Fallback FRED archive is not verified at the selected cutoff")


def _check_cpi(record, session, values):
    period = record["freshness"]["expected_observation_period"]
    vintage = record["initial_vintage"]
    degraded = "exception" in record
    calc = record["calculations"]
    _require(set(calc) == {"cpi_mom_pct", "cpi_yoy_pct"}, "Invalid CPI components")
    previous_vintage = calc["cpi_yoy_pct"]["initial_vintage"]
    if degraded:
        _require(day(previous_vintage) < day(vintage) and record["exception"] == dict(
            code=CPI_DEGRADED, missing_period=months_before_start(period, 12),
            missing_vintage=vintage, provider_marker=".", release_distance=1,
            eligible_release_dates=[previous_vintage, vintage], dependent_feature="real_rate_proxy_pct_points"),
            "Invalid missing-denominator evidence")
    for feature, lag in (("cpi_mom_pct", 1), ("cpi_yoy_pct", 12)):
        c = calc[feature]
        older = degraded and lag == 12
        p = months_before_start(period, 1) if older else period
        v = previous_vintage if older else vintage
        _require(c["observation_period"] == p and c["initial_vintage"] == v
                 and c["denominator_period"] == months_before_start(p, lag)
                 and c["age_calendar_days"] == (session-day(p)).days
                 and day(p) <= day(v) < day(c["eligibility_date"]) <= session,
                 "Invalid CPI component provenance")
        if degraded:
            from .current_state_timing import _calendar
            sessions = _calendar("NYSE", v, session).index
            _require(next(d.date() for d in sessions if d.date() > day(v)) == day(c["eligibility_date"]),
                     "Incorrect first eligible CPI session")
        n, d = c["numerator"], c["denominator"]
        _require(all(type(x) in (int, float) and math.isfinite(x) and x > 0 for x in (n, d))
                 and math.isclose(values[feature], 100*(n/d-1), rel_tol=1e-12, abs_tol=1e-12),
                 "CPI value differs from same-vintage inputs")
    _require(math.isclose(values["real_rate_proxy_pct_points"], values["fed_funds_target_midpoint_pct"]
                          - values["cpi_yoy_pct"], abs_tol=1e-12, rel_tol=1e-12), "Invalid real-rate proxy")


def _validate_source(key, record, session, cutoff, refreshed):
    eligible = instant(record["eligible_at"])
    published = record["published_at"]
    retrieved = instant(record["retrieved_at"])
    _require(eligible <= cutoff <= retrieved <= refreshed, "Invalid eligibility or retrieval order")
    _require(published is None or instant(published) <= eligible, "Publication after eligibility")
    _require(record["field"] == FIELDS[key] and isinstance(record["availability_basis"], str)
             and record["availability_basis"].strip(), "Invalid field or missing availability evidence")
    fresh = record["freshness"]
    period = fresh["expected_observation_period"]
    periods = [period]
    if key == GDP:
        q = pd.Period(period.replace("-Q", "Q"), "Q")
        observed = q.end_time.date()
        _require(str(q).replace("Q", "-Q") == period, "Invalid GDP quarter")
    else:
        observed = day(period)
    if key.startswith("ALFRED:") or key == GDP:
        released = day(record["release_date" if key == GDP else "initial_vintage"])
        _require(observed <= released < eligible.astimezone(NY).date(), "Invalid release eligibility")
        if key == GDP:
            _require(observed < released, "Quarter end is not an advance GDP release date")
        if key != GDP:
            _require(observed.day == 1, "Invalid reference month")
        if key == "ALFRED:CPIAUCSL":
            periods += [months_before_start(period, n) for n in (1, 13 if "exception" in record else 12)]
    if key == "FRED:EFFR":
        _require(observed < eligible.astimezone(NY).date(), "EFFR is not eligible on its observation date")
    if key.startswith("FRED:") and "fred_archived_metadata_verified" in record:
        _require(record["fred_archived_metadata_verified"] is True
                 and day(record["fred_realtime_date"]) <= session
                 and instant(record["fred_latest_update_at"]) <= eligible, "Invalid archived FRED evidence")
    _require(record["observation_periods"] == periods and observed <= eligible.astimezone(NY).date(),
             "Unexpected selected observation periods")
    status = CPI_DEGRADED if key == "ALFRED:CPIAUCSL" and "exception" in record else "CURRENT_AS_OF_CUTOFF"
    _require(fresh["status"] == status and type(fresh["age_calendar_days"]) is int
             and fresh["age_calendar_days"] == (session-observed).days, "Invalid freshness")
    if key in YAHOO:
        _require(type(record["usable_observations"]) is int and record["usable_observations"] >= 253
                 and record["window_end"] == period and day(record["window_start"]) < observed,
                 "Invalid rolling window")


def validate_market_state_snapshot(snapshot: dict[str, Any]) -> None:
    """Raise MarketStateRefreshError on invalid wire content; JSONB key order is immaterial."""
    cutoff = None
    affected = ()
    try:
        _require(set(snapshot) == TOP_KEYS and all(snapshot[k] == v for k, v in IDENTITY.items()),
                 "Invalid snapshot schema")
        t = instant(snapshot["information_cutoff_at"])
        cutoff = t.isoformat()
        session = day(snapshot["state_cutoff_date"])
        _require(t.astimezone(NY).date() == session == day(snapshot["sample_date"]), "Invalid live dates")
        from .current_state_timing import _calendar
        closes = _calendar("NYSE", session, session)
        _require(len(closes) == 1 and closes.iloc[0] == t, "Not the completed NYSE session close")
        refreshed = instant(snapshot["refreshed_at"])
        _require(t <= refreshed <= datetime.now(UTC), "Invalid refresh timestamp")
        values = snapshot["state_features"]
        _require(set(values) == set(STATE_KEYS) and all(type(v) in (int, float) and math.isfinite(v)
                                                      for v in values.values()), "Invalid state values")
        _require(snapshot["validation_status"] == "VALID" and set(snapshot["sources"]) == set(FIELDS),
                 "Missing provenance or invalid status")
        for key in FIELDS:
            affected = (key,)
            _validate_source(key, snapshot["sources"][key], session, t, refreshed)
        affected = ()
        bounds = [snapshot["sources"]["FRED:" + s]["observation_periods"] for s in ("DFEDTARL", "DFEDTARU")]
        _require(bounds[0] == bounds[1], "Policy bounds have different effective dates")
        _require(isinstance(snapshot["warnings"], list), "Invalid warnings")
        for w in snapshot["warnings"]:
            _require(set(w) == {"source", "code", "message"} and w["source"] in (None, *FIELDS)
                     and all(isinstance(w[k], str) and w[k].strip() for k in ("code", "message")),
                     "Invalid warning")
        cpi = snapshot["sources"]["ALFRED:CPIAUCSL"]
        _check_cpi(cpi, session, values)
        _require(math.isclose(values["yield_curve_slope_10y_2y_pct_points"],
                              values["ten_year_yield_pct"] - values["two_year_yield_pct"],
                              abs_tol=1e-12, rel_tol=1e-12), "Invalid yield curve slope")
        gdp = snapshot["sources"][GDP]
        corrected = "workbook_reported_date" in gdp
        if corrected:
            _require(day(gdp["workbook_reported_date"]) == pd.Period(
                gdp["observation_periods"][0], "Q").end_time.date()
                and bool(gdp["date_corroboration"]), "Invalid GDP correction provenance")
        _require([w for w in snapshot["warnings"] if w["code"] == GDP_CORRECTION["code"]] ==
                 ([GDP_CORRECTION] if corrected else []), "Invalid GDP correction warning")
        _require([w for w in snapshot["warnings"] if w["code"] == CPI_DEGRADED] ==
                 ([_cpi_warning(cpi)] if "exception" in cpi else []), "Invalid CPI warning")
        _check_session_fallback(snapshot["sources"], snapshot["warnings"], t, refreshed)
        json.dumps(snapshot, allow_nan=False)
    except Exception:
        raise MarketStateRefreshError("INVALID_SNAPSHOT", affected, cutoff,
                                      "Snapshot does not satisfy the Ridge v1 state contract.") from None


def _construct(root, plan, sources, releases):
    sampling = pd.DataFrame([dict(sample_date=plan.session, state_cutoff_date=plan.session)])
    frame, audits, *_ = build_state_for_cutoffs(sampling, raw_root=root, sessions=plan.sessions,
                                               initial_releases=releases)
    row = audits.iloc[0]
    # A backward as-of join alone would silently accept an older usable row.
    # Compare *actual selected* dates (and vintages) to the independent schedule.
    macro = {
        "FRED:DFEDTARL": ("fed_funds_target_midpoint",),
        "FRED:DFEDTARU": ("fed_funds_target_midpoint",),
        "FRED:EFFR": ("effective_fed_funds_rate",),
        "FRED:DGS10": ("ten_year_yield",), "FRED:DGS2": ("two_year_yield",),
        "ALFRED:CPIAUCSL": ("cpi_mom", "cpi_yoy"), "ALFRED:UNRATE": ("unemployment_rate",),
        GDP: ("real_gdp_qoq_annualized",),
    }
    for key, rule in plan.rules.items():
        if key == "ALFRED:CPIAUCSL":
            matches = all(row[p + "_source_observation"] == c["observation_period"] and
                          row[p + "_release_or_publication_date"] == c["initial_vintage"] and
                          row[p + "_availability_date"] == c["eligibility_date"]
                          for p in macro[key] for c in [sources[key]["calculations"][p + "_pct"]])
        elif key in macro:
            matches = all(row[p + "_source_observation"] == rule["expected_period"] and
                          ("release_date" not in rule or
                           row[p + "_release_or_publication_date"] == rule["release_date"]) and
                          day(row[p + "_availability_date"]) <= instant(rule["eligible_at"]).astimezone(NY).date()
                          for p in macro[key])
        else:
            prefix = "vix" if key == "FRED:VIXCLS" else YAHOO[key].name
            matches = row[prefix + "_source_date"] == sources[key]["freshness"]["expected_observation_period"]
        if not matches:
            raise MarketStateRefreshError("SELECTED_PERIOD_MISMATCH", [key], plan.cutoff.isoformat(),
                                          "Builder selected a different period or release than expected.")
    return dict(**IDENTITY, sample_date=plan.session, state_cutoff_date=plan.session,
                information_cutoff_at=plan.cutoff.isoformat(), refreshed_at=datetime.now(UTC).isoformat(),
                state_features={k: float(frame.iloc[0][k]) for k in STATE_KEYS}, sources=sources,
                validation_status="VALID", warnings=(
                    [GDP_CORRECTION.copy()]
                    if "workbook_reported_date" in sources[GDP] else [])
                + ([_cpi_warning(sources["ALFRED:CPIAUCSL"])] if "exception" in sources["ALFRED:CPIAUCSL"] else []))


def refresh_market_state(*, as_of: datetime | None = None) -> dict[str, Any]:
    """Build the newest complete state, with at most one verified session retry.

    Never substitutes a stored snapshot, fits a model, or persists state.
    """
    now = datetime.now(UTC)
    requested = now if as_of is None else as_of
    if not isinstance(requested, datetime) or requested.utcoffset() is None or requested > now:
        raise MarketStateRefreshError("INVALID_AS_OF", (), None, "Expected a nonfuture timezone-aware instant.")
    plan = resolve_schedule(requested.astimezone(UTC))
    try:
        temp_parent = Path(gettempdir()).resolve()
        if any(temp_parent.is_relative_to(path.resolve()) for path in
               (DATA_ROOT, PROJECT_ROOT / "data/scenario_playground", PROJECT_ROOT / "scenario_modeling/artifacts")):
            raise MarketStateRefreshError("UNSAFE_STORAGE", (), plan.cutoff.isoformat(),
                                          "System temp must not point into protected data or artifacts.")
        def build(candidate, *, latest_session=None):
            with TemporaryDirectory(prefix="insightpulse-refresh-", dir=temp_parent) as temp:
                root = Path(temp)
                sources, releases = (fetch_state_inputs(root, candidate, latest_session=latest_session)
                                     if latest_session else fetch_state_inputs(root, candidate))
                return _construct(root, candidate, sources, releases)
        try:
            snapshot = build(plan)
        except TerminalMarketObservationUnavailable as unavailable:
            prior = resolve_schedule(requested.astimezone(UTC), previous=True)
            snapshot = build(prior, latest_session=plan.session)
            key = unavailable.sources[0]
            info = dict(invoked_at=now.isoformat(), latest_completed_cutoff_at=plan.cutoff.isoformat(),
                        unavailable_observation_period=unavailable.period, session_distance=1,
                        provider_evidence="YAHOO_CHART_DAILY_EXPLICIT_NULL")
            snapshot["sources"][key]["session_fallback"] = info
            snapshot["warnings"].append(_session_warning(key, info))
        validate_market_state_snapshot(snapshot)
        return snapshot
    except MarketStateRefreshError:
        raise
    except Exception:
        raise MarketStateRefreshError("CONSTRUCTION_FAILED", tuple(FIELDS), plan.cutoff.isoformat(),
                                      "Could not construct all released state features.") from None
