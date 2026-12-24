"""Exact-source refresh inputs. No provider calls or downloads at import time.

Timing is independent evidence, not inferred from the latest returned value.
INSIGHTPULSE_STATE_TIMING_FILE may point to a trusted schedule document with
equity_closes (ordered UTC instants including the next scheduled close) and
by_session[YYYY-MM-DD][source] rules. Each rule has expected_period,
eligible_at, published_at (nullable), and availability_basis. Yahoo also
requires expected_bars (the instrument's last >=253 completed session dates);
ALFRED and GDP require release_date. Without an override, timing is resolved
from the maintained calendar extra and current provider evidence.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
import json
import math
import os
from pathlib import Path
import subprocess
import sys
from zoneinfo import ZoneInfo

import pandas as pd
import requests

from .cache import write_json_atomic
from .downloaders.atlanta_fed import TRACK_RECORD_URL
from .downloaders.fred import FRED_API_BASE, FRED_OBSERVATIONS_URL, request_fred_json
from .downloaders.public import download_document
from .feature_sources import (load_atlanta_gdp_track_record,
                              load_fred_series, load_yahoo_series, months_before_start)
from .state_features import MARKET_STATE_SPECS

YAHOO = {"Yahoo:" + s.source.split()[-1]: s for s in MARKET_STATE_SPECS}
FRED = ("DFEDTARL", "DFEDTARU", "EFFR", "DGS10", "DGS2", "VIXCLS")
ALFRED = ("CPIAUCSL", "UNRATE")
GDP = "AtlantaFed:BEA_advance"
FIELDS = {**{k: s.value_field for k, s in YAHOO.items()},
          **{"FRED:" + s: "value" for s in FRED},
          **{"ALFRED:" + s: "value" for s in ALFRED}, GDP: "TrackRecord!C"}
NY = ZoneInfo("America/New_York")


class MarketStateRefreshError(ValueError):
    """Only controlled messages, source identifiers and cutoffs cross this boundary."""

    def __init__(self, code, sources, cutoff, message):
        self.code, self.sources, self.cutoff = code, tuple(sources), cutoff
        super().__init__(f"{code}: {message} (sources={','.join(self.sources)}, cutoff={cutoff})")


def instant(value: str) -> datetime:
    ts = datetime.fromisoformat(value)
    if ts.utcoffset() != timedelta(0):
        raise ValueError("UTC timestamp required")
    return ts


def day(value: str) -> date:
    d = date.fromisoformat(value)
    if value != d.isoformat():
        raise ValueError("ISO date required")
    return d


@dataclass(frozen=True)
class Schedule:
    cutoff: datetime
    sessions: pd.DatetimeIndex
    rules: dict

    @property
    def session(self):
        return self.cutoff.astimezone(NY).date().isoformat()


def resolve_schedule(as_of, document=None, *, previous=False):
    """Fail before fetching if trusted evidence doesn't bracket the request."""
    cutoff = as_of.isoformat()
    source = ()
    try:
        if document is None:
            override = os.getenv("INSIGHTPULSE_STATE_TIMING_FILE")
            if override:
                document = json.loads(Path(override).read_text("utf-8"))
            else:
                from .current_state_timing import automatic_schedule_document
                document = automatic_schedule_document(as_of, previous=True) if previous else automatic_schedule_document(as_of)
        closes = [instant(x) for x in document["equity_closes"]]
        dates = [t.astimezone(NY).date() for t in closes]
        if dates != sorted(set(dates)) or not closes[0] <= as_of < closes[-1]:
            raise ValueError
        complete = [t for t in closes if t <= as_of]
        close = complete[-2 if previous else -1]
        cutoff = close.isoformat()
        session = close.astimezone(NY).date()
        rules = dict(document["by_session"][session.isoformat()])
        # A controlled override may supply either monthly rule explicitly.
        # Otherwise resolve it anew; the observation feed is not its own calendar.
        for series in ALFRED:
            key = "ALFRED:" + series
            if key not in rules:
                source = (key,)
                rules[key] = monthly_timing_rule(series, closes, close)
        if set(rules) != set(FIELDS):
            raise ValueError
        for key, rule in rules.items():
            source = (key,)
            eligible = instant(rule["eligible_at"])
            published = rule["published_at"]
            if (eligible > close or (published is not None and instant(published) > eligible)
                    or not isinstance(rule["availability_basis"], str) or not rule["availability_basis"].strip()):
                raise ValueError
            period = rule["expected_period"]
            if key == GDP:
                if str(pd.Period(period, "Q")).replace("Q", "-Q") != period:
                    raise ValueError
            else:
                if day(period) > eligible.astimezone(NY).date():
                    raise ValueError
            if key in YAHOO:
                bars = [day(x) for x in rule["expected_bars"]]
                if len(bars) < 253 or bars != sorted(set(bars)) or bars[-1] != day(period):
                    raise ValueError
                optional = rule.get("optional_completed_bars", {})
                if optional and (key not in ("Yahoo:CL=F", "Yahoo:DX-Y.NYB")
                                 or any(day(d) in dates or day(d) >= instant(t).astimezone(NY).date()
                                        or instant(t) > close for d, t in optional.items())):
                    raise ValueError
                if key in ("Yahoo:^GSPC", "Yahoo:^IXIC", "Yahoo:GLD"):
                    completed = [d for d, t in zip(dates, closes) if t <= eligible]
                    if bars[-253:] != completed[-253:] or (key == "Yahoo:^GSPC" and bars[-1] != session):
                        raise ValueError
            if key.startswith("ALFRED:") or key == GDP or key == "FRED:EFFR":
                released = day(period if key == "FRED:EFFR" else rule["release_date"])
                if key.startswith("ALFRED:") and (day(period).day != 1 or released < day(period)):
                    raise ValueError
                if key == GDP and released <= pd.Period(period.replace("-Q", "Q"), "Q").end_time.date():
                    raise ValueError
                # The supplied session history must actually bracket this release.
                if released < dates[0] or next(d for d in dates if d > released) > eligible.astimezone(NY).date():
                    raise ValueError
        if rules["FRED:DFEDTARL"]["expected_period"] != rules["FRED:DFEDTARU"]["expected_period"]:
            source = ("FRED:DFEDTARL", "FRED:DFEDTARU")
            raise ValueError
        return Schedule(close, pd.DatetimeIndex(dates), rules)
    except MarketStateRefreshError:
        raise
    except Exception:
        raise MarketStateRefreshError("TIMING_UNVERIFIED", source, cutoff,
                                      "Verified exchange and source availability schedules are required.") from None


def _yahoo_worker(root, session):
    # Dedicated process: yfinance's cookie/timezone cache location is process-global.
    from .downloaders.yahoo import _download_frame
    start = (pd.Timestamp(session) - pd.DateOffset(months=18)).date().isoformat()
    end = (day(session) + timedelta(days=1)).isoformat()
    for i, (key, spec) in enumerate(YAHOO.items()):
        frame = _download_frame(key.split(":")[1], start=start, end=end,
                                cache_location=root / "vendor-cache", configure_cache=(i == 0))
        frame.to_csv(root / "yahoo" / spec.filename, index=False)


def _fetch_yahoo(root, session):
    subprocess.run([sys.executable, "-m", "scenario_modeling.src.current_state_sources",
                    str(root), session], check=True, timeout=180, capture_output=True)


class TerminalMarketObservationUnavailable(MarketStateRefreshError):
    def __init__(self, key, cutoff, period):
        super().__init__("TERMINAL_OBSERVATION_UNAVAILABLE", (key,), cutoff,
                         f"Yahoo explicitly reported the required {FIELDS[key]} as null for {period}.")
        self.period = period


def _yahoo_explicit_null(key, period):
    """A successful vendor response with a matching explicit null, not a dropped row."""
    symbol = key.removeprefix("Yahoo:")
    response = requests.get("https://query1.finance.yahoo.com/v8/finance/chart/" + requests.utils.quote(symbol, safe=""),
                            params={"range": "1mo", "interval": "1d"},
                            headers={"User-Agent": "Mozilla/5.0"}, timeout=15)
    response.raise_for_status()
    chart = response.json()["chart"]
    if chart["error"] is not None or len(chart["result"]) != 1:
        raise ValueError("Unverified Yahoo chart")
    data = chart["result"][0]
    meta = data["meta"]
    if meta["symbol"] != symbol or meta["dataGranularity"] != "1d":
        raise ValueError("Yahoo chart instrument or interval mismatch")
    zone = ZoneInfo(meta["exchangeTimezoneName"])
    dates = [datetime.fromtimestamp(t, zone).date().isoformat() for t in data["timestamp"]]
    if dates != sorted(set(dates)):
        raise ValueError("Ambiguous daily dates")
    field = FIELDS[key]
    block, name = ("adjclose", "adjclose") if field == "Adj Close" else ("quote", "close")
    values = data["indicators"][block][0][name]
    if len(dates) != len(values):
        raise ValueError("Incomplete Yahoo arrays")
    return period in dates and values[dates.index(period)] is None


def _fred_request(series, **kwargs):
    payload = request_fred_json(FRED_OBSERVATIONS_URL, {"series_id": series, **kwargs})
    rows = payload["observations"]
    if not rows or len(rows) != int(payload["count"]) or int(payload.get("offset", 0)) != 0:
        raise ValueError("Incomplete FRED response")
    return payload


def _daily_archive(series, rule, schedule):
    """Verify the actual point-vintage response, not just the request parameters."""
    from .current_state_timing import _fred_updated
    vintage = rule.get("fred_vintage", schedule.session)
    if day(vintage) > day(schedule.session):
        raise ValueError("FRED vintage after cutoff")
    payload = _fred_request(series, observation_start=(day(schedule.session)-timedelta(days=60)).isoformat(),
                            observation_end=rule["expected_period"], realtime_start=vintage, realtime_end=vintage)
    updated = _fred_updated(series, vintage=vintage)
    if (any(row.get(k) != vintage for row in (payload, *payload["observations"])
            for k in ("realtime_start", "realtime_end"))
            or updated > instant(rule["eligible_at"]) or updated > schedule.cutoff
            or ("fred_last_updated" in rule and updated != instant(rule["fred_last_updated"]))):
        raise MarketStateRefreshError("TIMING_UNVERIFIED", ["FRED:" + series], schedule.cutoff.isoformat(),
                                      "FRED observation vintage or archived publication evidence disagrees.")
    return payload, dict(fred_realtime_date=vintage, fred_latest_update_at=updated.isoformat(),
                         fred_archived_metadata_verified=True)


def monthly_timing_rule(series, closes, cutoff):
    """Cross-check the scheduled release and its actual initial vintage.

    Date-only evidence is eligible at the next equity session's close,
    never on the release date. No cached or older success is substituted.
    """
    session = cutoff.astimezone(NY).date()
    start = (session - timedelta(days=100)).isoformat()
    end = session.isoformat()
    rid = {"CPIAUCSL": 10, "UNRATE": 50}[series]
    calendar = request_fred_json(FRED_API_BASE + "/release/dates", dict(
        release_id=rid, realtime_start=start, realtime_end=end,
        include_release_dates_with_no_data="true"))
    dates = calendar["release_dates"]
    if len(dates) != int(calendar["count"]) or any(int(r["release_id"]) != rid for r in dates):
        raise ValueError("Incomplete or unexpected release calendar")
    released = max(day(r["date"]) for r in dates if day(r["date"]) < session)
    if (session - released).days > 45:
        raise ValueError("Monthly calendar is stale")
    rows = _fred_request(series, output_type=4, observation_start=start, observation_end=end,
                         realtime_start=start, realtime_end=released.isoformat())["observations"]
    latest = max(rows, key=lambda r: day(r["date"]))
    if (latest["realtime_start"] != released.isoformat() or latest["value"] == "."
            or not math.isfinite(float(latest["value"]))):
        raise ValueError("Scheduled release has no matching first vintage")
    eligible = next(t for t in closes if released < t.astimezone(NY).date() and t <= cutoff)
    return dict(expected_period=latest["date"], release_date=released.isoformat(),
                eligible_at=eligible.isoformat(), published_at=None,
                availability_basis=f"FRED release {rid} calendar and ALFRED initial vintage; next equity close.")


def _initial_release(series, rule, session, root, *, lags=(1, 12), allow_missing_year=False):
    period, vintage = rule["expected_period"], rule["release_date"]
    # output_type=4 explicitly requests initial observations. Start the realtime
    # interval at the reference period, never at the start of a recent chunk.
    first = _fred_request(series, output_type=4, observation_start=period, observation_end=period,
                          realtime_start=period, realtime_end=session)["observations"]
    if len(first) != 1 or first[0]["date"] != period or first[0]["realtime_start"] != vintage:
        raise MarketStateRefreshError("INITIAL_VINTAGE_UNVERIFIED", ["ALFRED:" + series], session,
                                      "Initial-release response disagrees with the expected period or vintage.")
    periods = [period]
    if series == "CPIAUCSL":
        periods += [months_before_start(period, n) for n in lags]
    panel_data = _fred_request(series, output_type=2, observation_start=min(periods),
                               observation_end=period, vintage_dates=vintage)
    write_json_atomic(root / "alfred" / f"{series}.vintage_{vintage}.json", panel_data)
    field = series + "_" + vintage.replace("-", "")
    if allow_missing_year and any(r["date"] == periods[-1] and r.get(field) == "."
                                  for r in panel_data["observations"]):
        expected = {months_before_start(period, i) for i in range(13)}
        rows = panel_data["observations"]
        if (len(rows) != len(expected) or {r["date"] for r in rows} != expected
                or any(field not in r for r in rows)):
            raise ValueError("Incomplete CPI vintage response cannot authorize degraded freshness")
    values = []
    for p in periods:
        cells = [r.get(field) for r in panel_data["observations"] if r["date"] == p]
        if allow_missing_year and p == periods[-1] and cells == ["."]:
            # Only the provider's explicit missing sentinel, not an absent
            # row, missing column, malformed payload, or failed request.
            values.append(None)
        elif len(cells) != 1 or cells[0] in (None, "", "."):
            raise MarketStateRefreshError("MISSING_VINTAGE_CELL", ["ALFRED:" + series], session,
                                          f"Observation {p} is absent at first vintage {vintage}.") from None
        else:
            values.append(float(cells[0]))
    if (not all(math.isfinite(v) for v in values if v is not None) or values[0] != float(first[0]["value"])
            or (series == "CPIAUCSL" and any(v <= 0 for v in values if v is not None))):
        raise ValueError("Invalid or inconsistent first vintage")
    return periods, pd.DataFrame([dict(observation_date=period, release_date=vintage, value=values[0])]), values


CPI_DEGRADED = "CPI_YOY_ONE_RELEASE_EARLIER"


def _cpi_input(rule, schedule, root):
    session = schedule.session
    period, vintage = rule["expected_period"], rule["release_date"]
    def component(p, v, lag, numerator, denominator):
        eligible = next(d.date() for d in schedule.sessions if d.date() > day(v))
        if eligible > day(session):
            raise ValueError("CPI not yet eligible")
        return dict(observation_period=p, initial_vintage=v, eligibility_date=eligible.isoformat(),
                    age_calendar_days=(day(session)-day(p)).days, denominator_period=months_before_start(p, lag),
                    numerator=numerator, denominator=denominator)
    periods, releases, values = _initial_release("CPIAUCSL", rule, session, root, allow_missing_year=True)
    mom = component(period, vintage, 1, *values[:2])
    extra = dict(initial_vintage=vintage)
    if values[2] is not None:
        yoy = component(period, vintage, 12, values[0], values[2])
    else:
        start = (day(vintage) - timedelta(days=100)).isoformat()
        calendar = request_fred_json(FRED_API_BASE + "/release/dates", dict(
            release_id=10, realtime_start=start, realtime_end=session, include_release_dates_with_no_data="true"))
        rows = calendar["release_dates"]
        if len(rows) != int(calendar["count"]) or any(int(r["release_id"]) != 10 for r in rows):
            raise ValueError("Incomplete CPI release calendar")
        dates = sorted({day(r["date"]) for r in rows if day(r["date"]) < day(session)})
        if len(dates) < 2 or dates[-1] != day(vintage):
            raise ValueError("Calendar does not corroborate latest CPI release")
        previous, prior_vintage = months_before_start(period, 1), dates[-2].isoformat()
        prior_rule = dict(expected_period=previous, release_date=prior_vintage)
        _, previous_release, prior = _initial_release("CPIAUCSL", prior_rule, session, root, lags=(12,))
        yoy = component(previous, prior_vintage, 12, *prior)
        releases = pd.concat([previous_release, releases], ignore_index=True)
        periods = list(dict.fromkeys([period, mom["denominator_period"], previous, yoy["denominator_period"]]))
        extra.update(exception=dict(code=CPI_DEGRADED, missing_period=months_before_start(period, 12),
                                    missing_vintage=vintage, provider_marker=".", release_distance=1,
                                    eligible_release_dates=[prior_vintage, vintage],
                                    dependent_feature="real_rate_proxy_pct_points"))
    extra["calculations"] = dict(cpi_mom_pct=mom, cpi_yoy_pct=yoy)
    return periods, releases, extra


def _gdp_date_evidence(root, rule, session):
    """Correct a quarter-end placeholder only with independent date AND value corroboration.

    The full-precision model input remains TrackRecord!C. No frozen data is rewritten.
    The expected advance release date comes from the trusted timing schedule.
    """
    frame, _ = load_atlanta_gdp_track_record(raw_root=root)
    period, released = rule["expected_period"], rule["release_date"]
    row = frame.loc[frame.observation_period.eq(period)].copy()
    if len(row) != 1:
        raise MarketStateRefreshError("SELECTED_PERIOD_MISMATCH", [GDP], session, "Missing expected quarter.")
    recorded = row.iloc[0].release_date
    if recorded == released and not rule.get("require_gdp_initial"):
        return None, {}
    q = pd.Period(period.replace("-Q", "Q"), "Q")
    first_day = q.start_time.date().isoformat()
    if recorded in (released, q.end_time.date().isoformat()) and released < session:
        first = _fred_request("A191RL1Q225SBEA", output_type=4, observation_start=first_day,
                              observation_end=first_day, realtime_start=first_day,
                              realtime_end=session)["observations"]
        if (len(first) == 1 and first[0]["date"] == first_day and first[0]["realtime_start"] == released
                and round(float(row.iloc[0].bea_advance_qoq_saar_pct), 1) == float(first[0]["value"])):
            if recorded == released:
                return None, dict(date_corroboration="BEA announcement and matching ALFRED initial GDP print")
            corrected = frame.copy()
            corrected.loc[row.index, "release_date"] = released
            return corrected, dict(workbook_reported_date=recorded,
                                   date_corroboration="Scheduled BEA advance release and matching ALFRED initial GDP print")
    raise MarketStateRefreshError("SELECTED_PERIOD_MISMATCH", [GDP], session,
                                  "TrackRecord date disagrees with independent advance-release evidence.")


def fetch_state_inputs(root: Path, schedule: Schedule, *, latest_session=None):
    """Populate a fresh temporary raw root only. Never reuse a cached success."""
    from .config import DATA_ROOT, PROJECT_ROOT
    if (root.resolve().is_relative_to(DATA_ROOT.resolve())
            or root.resolve().is_relative_to((PROJECT_ROOT / "data/scenario_playground").resolve())
            or any(root.iterdir())):
        raise MarketStateRefreshError("UNSAFE_STORAGE", (), schedule.session, "Empty isolated scratch required.")
    provenance, releases = {}, {}
    affected = tuple(YAHOO)
    terminal_error = None
    try:
        (root / "yahoo").mkdir()
        _fetch_yahoo(root, latest_session or schedule.session)
        yahoo_retrieved = datetime.now(UTC).isoformat()
        # Check every other source before CPI so a CPI failure is not mistaken
        # for proof that sources not reached are also ready.
        cpi = "ALFRED:CPIAUCSL"
        checks = [k for k in FIELDS if k != cpi] + [cpi]
        for key in checks:
            field = FIELDS[key]
            affected = (key,)
            rule = schedule.rules[key]
            period = rule["expected_period"]
            periods = [period]
            extra = {}
            if key in YAHOO:
                spec = YAHOO[key]
                values, path = load_yahoo_series(spec.filename, field, raw_root=root)
                expected = pd.to_datetime(rule["expected_bars"][-253:])
                optional = rule.get("optional_completed_bars", {})
                candidates = expected.union(pd.to_datetime(list(optional)))
                values = values.loc[expected[0]:candidates[-1]]
                # The fallback still takes its prices from the earlier cutoff.
                # Later rows are inspected only to reject potentially back-adjusted history.
                if latest_session is not None:
                    raw = pd.read_csv(path)
                    if key == "Yahoo:GLD" or "Stock Splits" in raw:
                        actions = ["Stock Splits"] if key != "Yahoo:GLD" else ["Stock Splits", "Dividends"]
                        if "Capital Gains" in raw and key == "Yahoo:GLD":
                            actions += ["Capital Gains"]
                        after = raw.loc[pd.to_datetime(raw["Date"]).gt(pd.Timestamp(period)), actions]
                        if key == "Yahoo:GLD":
                            # A missing adjusted price can qualify; an absent action
                            # row (or missing action value) is not evidence of zero.
                            dates = pd.to_datetime(raw["Date"])
                            if len(raw.loc[dates.eq(pd.Timestamp(latest_session))]) != 1:
                                raise ValueError("Missing GLD corporate-action evidence")
                        if after.isna().any().any() or not after.apply(pd.to_numeric, errors="raise").eq(0).all().all():
                            raise ValueError("Post-cutoff corporate action prevents reliable historical prices")
                missing = expected.difference(values.index)
                if (not values.index.isin(candidates).all() or not values.map(math.isfinite).all()
                        or len(missing)):
                    # The processed adapter drops null rows: confirm the price
                    # is truly unavailable, rather than accepting malformed data.
                    if (latest_session is None and terminal_error is None and missing.equals(expected[-1:])
                            and values.index.isin(candidates).all() and values.map(math.isfinite).all()):
                        raw = pd.read_csv(path, keep_default_na=False)
                        dates = pd.to_datetime(raw["Date"], errors="raise")
                        terminal = raw.loc[dates.eq(expected[-1]), field]
                        if (not dates.duplicated().any() and dates.notna().all()
                                and (terminal.empty or terminal.tolist() == [""])
                                and _yahoo_explicit_null(key, period)):
                            terminal_error = TerminalMarketObservationUnavailable(key, schedule.cutoff.isoformat(), period)
                            continue
                    raise MarketStateRefreshError("INCOMPLETE_WINDOW", affected, schedule.cutoff.isoformat(),
                                                  "Required completed bars are missing or nonfinite.")
                values = values.iloc[-253:]
                period = values.index[-1].date().isoformat()
                periods = [period]
                values.rename(field).rename_axis("Date").to_csv(path)
                extra.update(window_start=values.index[0].date().isoformat(), window_end=period,
                             usable_observations=len(values))
            elif key.startswith("FRED:"):
                series = key.split(":")[1]
                payload, extra = _daily_archive(series, rule, schedule)
                write_json_atomic(root / "fred" / f"{series}.observations.json", payload)
                values, _ = load_fred_series(series, raw_root=root)
                if values.index[-1].date().isoformat() != period or not math.isfinite(values.iloc[-1]):
                    raise MarketStateRefreshError("MISSING_EXPECTED_PRINT", affected, schedule.cutoff.isoformat(),
                                                  "Missing or nonfinite expected daily observation.")
            elif key.startswith("ALFRED:"):
                series = key.split(":")[1]
                if series == "CPIAUCSL":
                    periods, releases[series], extra = _cpi_input(rule, schedule, root)
                else:
                    periods, releases[series], _ = _initial_release(series, rule, schedule.session, root)
                    extra["initial_vintage"] = rule["release_date"]
            else:
                meta = download_document(source_key="atlanta_fed", source_dir=root / "atlanta_fed",
                                         dataset_name="gdpnow_track_record", filename="GDPTrackingModelDataAndForecasts.xlsx",
                                         url=TRACK_RECORD_URL, note="BEA advance actual", refresh=True,
                                         expected_file_signature=b"PK\x03\x04")
                if meta.get("retrieval_status") != "SUCCESSFULLY_DOWNLOADED":
                    raise ValueError("TrackRecord unavailable")
                extra["release_date"] = rule["release_date"]
                if "release_evidence_url" in rule:
                    extra["release_evidence_url"] = rule["release_evidence_url"]
                corrected, evidence = _gdp_date_evidence(root, rule, schedule.session)
                extra.update(evidence)
                if corrected is not None:
                    releases["BEA_ADVANCE"] = corrected
            observed = (pd.Period(period.replace("-Q", "Q"), "Q").end_time.date()
                        if key == GDP else day(period))
            provenance[key] = dict(field=field, observation_periods=periods,
                                   published_at=rule["published_at"],
                                   eligible_at=rule.get("optional_completed_bars", {}).get(period, rule["eligible_at"]),
                                   availability_basis=rule["availability_basis"],
                                   retrieved_at=yahoo_retrieved if key in YAHOO else datetime.now(UTC).isoformat(),
                                   freshness=dict(status=CPI_DEGRADED if "exception" in extra else "CURRENT_AS_OF_CUTOFF", expected_observation_period=period,
                                                  age_calendar_days=(day(schedule.session)-observed).days), **extra)
        if terminal_error is not None:
            raise terminal_error
        return provenance, releases
    except MarketStateRefreshError:
        raise
    except Exception:
        raise MarketStateRefreshError("SOURCE_INVALID_OR_UNAVAILABLE", affected, schedule.cutoff.isoformat(),
                                      "Expected observations, release evidence, or provider response unavailable.") from None


if __name__ == "__main__":
    _yahoo_worker(Path(sys.argv[1]), sys.argv[2])
