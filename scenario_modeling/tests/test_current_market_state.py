"""Task 2 tests: synthetic data only; no research caches, labels, training or network."""
from copy import deepcopy
from datetime import UTC, date, datetime
from io import BytesIO
import json
import math
from pathlib import Path
import statistics
import subprocess
import sys
import tempfile
import tomllib
import unittest
from unittest.mock import Mock, patch
from zipfile import ZipFile

import pandas as pd

from scenario_modeling.src import current_market_state as cms
from scenario_modeling.src import current_state_sources as src


AS_OF = datetime(2024, 7, 4, 16, tzinfo=UTC)
SESSION = "2024-07-03"
CLOSE = SESSION + "T17:00:00Z"


def fixture_schedule():
    sessions = pd.bdate_range("2023-01-02", "2024-07-09").difference(pd.to_datetime(["2024-07-04"]))
    dates = sessions.strftime("%Y-%m-%d").tolist()
    closes = [CLOSE if d == SESSION else d + "T20:00:00Z" for d in dates]
    rules = {}
    for key in src.FIELDS:
        period = SESSION
        extra = {}
        if key in src.YAHOO:
            if key in ("Yahoo:CL=F", "Yahoo:DX-Y.NYB"):
                period = "2024-07-02"  # Today's session hasn't finished for this asset.
            extra["expected_bars"] = [d for d in dates if d <= period][-253:]
        elif key == "FRED:EFFR":
            period = "2024-07-02"
        elif key.startswith("ALFRED:"):
            period = "2024-05-01"
            extra["release_date"] = "2024-06-07"
        elif key == src.GDP:
            period = "2024-Q1"
            extra["release_date"] = "2024-04-25"
        rules[key] = dict(expected_period=period, eligible_at=CLOSE, published_at=None,
                          availability_basis="Synthetic independent eligible-period schedule", **extra)
    return dict(equity_closes=closes, by_session={SESSION: rules})


def workbook():
    data = BytesIO()
    ns = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
    rel = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    serial = lambda text: (date.fromisoformat(text) - date(1899, 12, 30)).days
    cells = "".join(f'<c r="{col}1"><v>{v}</v></c>' for col, v in
                    zip("ABCD", (serial("2024-03-31"), 9, 2.5, serial("2024-04-25"))))
    with ZipFile(data, "w") as z:
        z.writestr("xl/workbook.xml", f'<workbook xmlns="{ns}" xmlns:r="{rel}"><sheets>'
                   '<sheet name="TrackRecord" r:id="r1"/></sheets></workbook>')
        z.writestr("xl/_rels/workbook.xml.rels", '<Relationships><Relationship Id="r1" '
                   'Target="worksheets/sheet1.xml"/></Relationships>')
        z.writestr("xl/worksheets/sheet1.xml", f'<worksheet xmlns="{ns}"><sheetData><row>'
                   f'{cells}</row></sheetData></worksheet>')
    return data.getvalue()


class RefreshTests(unittest.TestCase):
    def setUp(self):
        self.doc = fixture_schedule()
        self.rules = self.doc["by_session"][SESSION]
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.policy = Path(self.directory.name) / "rules.json"
        self.patch("os.environ", None, env=True)
        self.patch("socket.socket.connect", AssertionError("network access forbidden"))
        self.patch("scenario_modeling.src.current_state_sources._fetch_yahoo", self.worker)
        self.quote = self.patch("yfinance.download", self.yahoo)
        self.patch("yfinance.set_tz_cache_location", lambda *_: None)
        self.patch("requests.get", self.http)
        self.scratch = None
        self.mode = ""

    def patch(self, name, func, env=False):
        ctx = (patch.dict(name, INSIGHTPULSE_STATE_TIMING_FILE=str(self.policy), FRED_API_KEY="synthetic")
               if env else patch(name, side_effect=func))
        self.addCleanup(ctx.stop)
        return ctx.start()

    def worker(self, root, session):
        self.scratch = root
        src._yahoo_worker(root, session)

    def yahoo(self, **kwargs):
        self.assertFalse(kwargs["auto_adjust"])
        key = "Yahoo:" + kwargs["tickers"]
        dates = self.rules[key]["expected_bars"] + ["2024-07-05"]
        if self.mode in ("gap", "short") and key == "Yahoo:^GSPC":
            del dates[12:13 if self.mode == "gap" else 100]
        values = list(range(100, 100 + len(dates)))
        return pd.DataFrame({"Close": values, "Adj Close": [v + 100 for v in values]},
                            index=pd.to_datetime(dates))

    def http(self, url, params=None, **kwargs):
        if url == src.TRACK_RECORD_URL:
            return Mock(content=workbook(), status_code=200, headers={})
        from scenario_modeling.src.current_state_timing import FRED_SERIES_URL
        if url == FRED_SERIES_URL:
            v = params["realtime_start"]
            return Mock(json=lambda: dict(seriess=[dict(id=params["series_id"], realtime_start=v,
                        realtime_end=v, last_updated=v + "T12:00:00+00:00")]))
        self.assertEqual(url, src.FRED_OBSERVATIONS_URL)
        series = params["series_id"]
        if self.mode == "failed" and series == "EFFR":
            raise RuntimeError("credential-never-echo")
        if series in src.ALFRED:
            period, vintage = "2024-05-01", "2024-06-07"
            value = 120 if series == "CPIAUCSL" else 4
            if params["output_type"] == 4:
                self.assertEqual(params["realtime_start"], period)
                rows = [dict(date=period, realtime_start="2024-06-08" if self.mode == "revision" else vintage,
                             value=str(value))]
            else:
                field = series + "_" + vintage.replace("-", "")
                rows = [{"date": period, field: value}, {"date": "2024-04-01", field: 110},
                        {"date": "2023-05-01", field: 100}]
                if series == "UNRATE":
                    rows = rows[:1]
                if self.mode == "denominator" and series == "CPIAUCSL":
                    rows.pop()
        else:
            values = dict(DFEDTARL=3, DFEDTARU=4, EFFR=3.2, DGS10=4.5, DGS2=4, VIXCLS=15)
            period = params["observation_end"]
            if self.mode == "stale" and series == "VIXCLS":
                period = "2024-07-02"
            rows = [dict(date=period, value=values[series])]
        payload = {"count": len(rows), "observations": rows}
        if series in src.FRED:
            dates = {k: params[k] for k in ("realtime_start", "realtime_end")}
            payload.update(dates)
            for r in rows:
                r.update(dates)
        return Mock(json=lambda: payload)

    def refresh(self, at=AS_OF):
        self.policy.write_text(json.dumps(self.doc), encoding="utf-8")
        return cms.refresh_market_state(as_of=at)

    def test_complete_snapshot_and_original_transformations(self):
        snapshot = self.refresh()
        self.assertEqual(self.quote.call_count, 5)
        self.assertFalse(self.scratch.exists())
        self.assertEqual(len(snapshot["sources"]), 14)
        self.assertEqual(snapshot["sample_date"], SESSION)
        f = snapshot["state_features"]
        self.assertEqual(len(f), 45)
        self.assertNotIn("oil_volatility_20d_annualized_pct", f)
        expected = [3.5, 3.2, 100*(120/110-1), 20, 4, 2.5, 4.5, 4, .5, -16.5, 15]
        for name, key in zip(("sp500", "nasdaq", "gold", "oil", "dxy"), src.YAHOO):
            start = 200 if name == "gold" else 100
            xs = list(range(start, start+253))
            p = xs[-1]
            vals = [100*(p/xs[-6]-1), 100*(p/xs[-22]-1)]
            if name != "oil":
                vals.append(100*math.sqrt(252)*statistics.stdev(b/a-1 for a,b in zip(xs[-21:], xs[-20:])))
            vals += [0, 100*(p/statistics.mean(xs[-50:])-1), 100*(p/statistics.mean(xs[-200:])-1),
                     (p-statistics.mean(xs[-252:]))/statistics.stdev(xs[-252:])]
            expected.extend(vals)
            self.assertEqual(snapshot["sources"][key]["window_end"], self.rules[key]["expected_period"])
        self.assertEqual(tuple(f), cms.STATE_KEYS)
        for name, exp in zip(f, expected, strict=True):
            self.assertAlmostEqual(f[name], exp, places=9, msg=name)
        cms.validate_market_state_snapshot(json.loads(json.dumps(snapshot, sort_keys=True, allow_nan=False)))

    def test_release_schema_and_runtime_signature(self):
        import inspect
        from scenario_modeling.src.scenario_runtime import ScenarioModelRuntime
        params = inspect.signature(ScenarioModelRuntime.predict).parameters
        self.assertTrue(set(("current_state","state_sample_date","state_cutoff_date")) <= params.keys())
        path = Path(__file__).resolve().parents[1] / "artifacts/scenario_playground_ridge/v1.0.0/feature_columns.json"
        if not path.exists():
            self.skipTest("Separate Ridge bundle not installed")
        schema = json.loads(path.read_text())
        self.assertEqual(schema["schema_version"], cms.SCHEMA)
        self.assertEqual(tuple(schema["ordered_feature_columns"][13:]), cms.STATE_KEYS)

    def test_early_close_holiday_weekend_and_preclose(self):
        self.assertEqual(src.resolve_schedule(AS_OF, self.doc).session, SESSION)
        for prior, at in [("2024-07-02","2024-07-03T16:59:59Z"),("2024-07-05","2024-07-07T12:00:00Z")]:
            doc = deepcopy(self.doc)
            # Missing source policies for the *actual* selected session must not fall back to July 3.
            with self.assertRaises(src.MarketStateRefreshError) as cm:
                src.resolve_schedule(src.instant(at), doc)
            self.assertTrue(cm.exception.cutoff.startswith(prior))

    def test_unverified_schedule_and_after_cutoff_publication(self):
        with self.assertRaisesRegex(src.MarketStateRefreshError, "TIMING_UNVERIFIED"):
            cms.refresh_market_state(as_of=AS_OF)  # file does not exist
        self.rules["FRED:DGS10"]["published_at"] = "2024-07-03T18:00:00Z"
        with self.assertRaisesRegex(src.MarketStateRefreshError, "TIMING_UNVERIFIED"):
            self.refresh()
        self.quote.assert_not_called()

    def test_default_public_refresh_calls_automatic_resolver_each_time(self):
        with patch.dict("os.environ", INSIGHTPULSE_STATE_TIMING_FILE=""), patch(
                "scenario_modeling.src.current_state_timing.automatic_schedule_document",
                side_effect=lambda at: deepcopy(self.doc)) as resolve:
            cms.refresh_market_state(as_of=AS_OF)
            self.mode = "denominator"
            with self.assertRaisesRegex(src.MarketStateRefreshError, "MISSING_VINTAGE_CELL"):
                cms.refresh_market_state(as_of=AS_OF)
            self.assertEqual(resolve.call_count, 2)

    def test_reject_same_session_release(self):
        self.rules["ALFRED:CPIAUCSL"]["release_date"] = SESSION
        with self.assertRaisesRegex(src.MarketStateRefreshError, "TIMING_UNVERIFIED"):
            self.refresh()

    def test_bounds_require_common_date(self):
        self.rules["FRED:DFEDTARL"]["expected_period"] = "2024-07-02"
        with self.assertRaisesRegex(src.MarketStateRefreshError, "TIMING_UNVERIFIED"):
            self.refresh()

    def test_delayed_gdp(self):
        self.rules[src.GDP].update(expected_period="2024-Q2", release_date="2024-07-01")
        with self.assertRaisesRegex(src.MarketStateRefreshError, "SELECTED_PERIOD_MISMATCH"):
            self.refresh()

    def test_quarter_end_cannot_be_gdp_publication(self):
        self.rules[src.GDP]["release_date"] = "2024-03-31"
        with self.assertRaisesRegex(src.MarketStateRefreshError, "TIMING_UNVERIFIED"):
            self.refresh()
        self.quote.assert_not_called()
        self.rules[src.GDP]["release_date"] = "2024-04-25"
        snapshot = self.refresh()
        snapshot["sources"][src.GDP]["release_date"] = "2024-03-31"
        with self.assertRaisesRegex(src.MarketStateRefreshError, "INVALID_SNAPSHOT"):
            cms.validate_market_state_snapshot(snapshot)

    def test_live_gdp_date_correction_preserves_value_and_requires_independent_match(self):
        frame = pd.DataFrame([dict(observation_period="2024-Q1", release_date="2024-03-31",
                                   bea_advance_qoq_saar_pct=2.534)])
        first = dict(date="2024-01-01", realtime_start="2024-04-25", value="2.5")
        with patch.object(src, "load_atlanta_gdp_track_record", return_value=(frame, None)), \
                patch.object(src, "_fred_request", return_value=dict(observations=[first])):
            corrected, evidence = src._gdp_date_evidence(None, self.rules[src.GDP], SESSION)
            self.assertEqual(evidence["workbook_reported_date"], "2024-03-31")
            self.assertEqual(corrected.iloc[0].release_date, "2024-04-25")
            self.assertEqual(corrected.iloc[0].bea_advance_qoq_saar_pct, 2.534)
            self.assertEqual(frame.iloc[0].release_date, "2024-03-31")
            for key, wrong in (("realtime_start", "2024-04-26"), ("value", "2.8")):
                with patch.dict(first, {key: wrong}), self.assertRaisesRegex(
                        src.MarketStateRefreshError, "SELECTED_PERIOD_MISMATCH"):
                    src._gdp_date_evidence(None, self.rules[src.GDP], SESSION)

    def test_missing_year_ago_cpi_identifies_period_and_never_overwrites(self):
        prior = self.refresh()
        saved = json.dumps(prior, sort_keys=True, allow_nan=False)
        self.mode = "denominator"
        with self.assertRaisesRegex(src.MarketStateRefreshError, "2023-05-01.*2024-06-07"):
            self.refresh()
        self.assertEqual(json.dumps(prior, sort_keys=True, allow_nan=False), saved)
        self.assertFalse(self.scratch.exists())

    def cpi_provider(self, url, params=None, **kwargs):
        if url == src.FRED_API_BASE + "/release/dates":
            dates = ["2024-05-10", "2024-06-07"]
            if self.mode == "intervening":
                dates.insert(1, "2024-05-24")
            return Mock(json=lambda: dict(count=len(dates), release_dates=[
                dict(release_id=10, date=d) for d in dates]))
        if not params or params.get("series_id") != "CPIAUCSL":
            return self.http(url, params=params, **kwargs)
        period = params["observation_end"]
        prev = period == "2024-04-01"
        vintage = {"2024-04-01":"2024-05-10", "2024-05-01":"2024-06-07",
                   "2024-06-01":"2024-07-01"}[period]
        if self.mode == "offline" and not prev:
            raise TimeoutError()
        current = 111 if prev else 120
        if params["output_type"] == 4:
            rows = [dict(date=period, realtime_start=vintage, value=str(current))]
        else:
            field = "CPIAUCSL_" + vintage.replace("-", "")
            rows = [dict(date=src.months_before_start(period, n), **{field: str(val)})
                    for n, val in enumerate([current, 110] + [100]*10 + [99])]
            if not prev and self.mode != "complete":
                rows[-1][field] = "."
                if self.mode == "partial":
                    rows.pop(3)
                if self.mode == "absent":
                    rows.pop()
            if prev and self.mode == "prior_missing":
                rows[-1][field] = "."
        return Mock(json=lambda: dict(count=len(rows), observations=rows))

    def test_verified_one_release_exception_and_recovery(self):
        with patch("requests.get", side_effect=self.cpi_provider):
            s = self.refresh()
            c = s["sources"]["ALFRED:CPIAUCSL"]
            self.assertEqual(c["freshness"]["status"], src.CPI_DEGRADED)
            self.assertEqual(c["calculations"]["cpi_mom_pct"]["observation_period"], "2024-05-01")
            self.assertEqual(c["calculations"]["cpi_yoy_pct"]["initial_vintage"], "2024-05-10")
            self.assertAlmostEqual(s["state_features"]["cpi_yoy_pct"], 100*(111/99-1))
            self.assertAlmostEqual(s["state_features"]["cpi_mom_pct"], 100*(120/110-1))
            self.assertAlmostEqual(s["state_features"]["real_rate_proxy_pct_points"], 3.5-100*(111/99-1))
            cms.validate_market_state_snapshot(json.loads(json.dumps(s, allow_nan=False)))
            for change in ("warnings","release_distance","age_calendar_days","denominator_period","value"):
                bad = deepcopy(s)
                record = bad["sources"]["ALFRED:CPIAUCSL"]
                if change == "warnings":
                    bad["warnings"] = []
                elif change == "release_distance":
                    record["exception"][change] = 2
                elif change == "value":
                    bad["state_features"]["real_rate_proxy_pct_points"] = 0
                else:
                    record["calculations"]["cpi_yoy_pct"][change] = 0
                with self.assertRaises(src.MarketStateRefreshError):
                    cms.validate_market_state_snapshot(bad)
            self.mode = "complete"
            self.rules["ALFRED:CPIAUCSL"].update(expected_period="2024-06-01", release_date="2024-07-01")
            recovered = self.refresh()
            self.assertNotIn("exception", recovered["sources"]["ALFRED:CPIAUCSL"])
            self.assertFalse(recovered["warnings"])

    def test_cpi_exception_fails_closed_on_insufficient_evidence(self):
        with patch("requests.get", side_effect=self.cpi_provider):
            for mode in ("partial", "absent", "intervening", "offline", "prior_missing"):
                with self.subTest(mode=mode), self.assertRaises(src.MarketStateRefreshError) as cm:
                    self.mode = mode
                    self.refresh()
                self.assertEqual(cm.exception.sources, ("ALFRED:CPIAUCSL",))

    def test_latest_complete_state_and_bounded_retry(self):
        previous = "2024-07-02"
        prior = deepcopy(self.rules)
        days = [src.instant(t).astimezone(src.NY).date().isoformat() for t in self.doc["equity_closes"]]
        for key, rule in prior.items():
            rule["eligible_at"] = previous + "T20:00:00Z"
            if key in src.YAHOO:
                last = "2024-07-01" if key in ("Yahoo:CL=F", "Yahoo:DX-Y.NYB") else previous
                rule.update(expected_period=last, expected_bars=[d for d in days if d <= last][-253:])
            elif key == "FRED:EFFR":
                rule["expected_period"] = "2024-07-01"
            elif key.startswith("FRED:"):
                rule["expected_period"] = previous
        self.doc["by_session"][previous] = prior
        self.policy.write_text(json.dumps(self.doc), encoding="utf-8")

        class Clock(datetime):
            @classmethod
            def now(cls, tz=None):
                return cls(2024, 7, 4, 16, tzinfo=UTC)

        def quotes(**kwargs):
            symbol = kwargs["tickers"]
            if self.mode == "outage" and symbol == "GLD":
                raise TimeoutError()
            out = pd.DataFrame({"Close": range(1, len(days)+1), "Adj Close": range(1, len(days)+1),
                                "Stock Splits": 0., "Dividends": 0.}, index=pd.to_datetime(days))
            if symbol == "GLD" and self.mode != "complete":
                out.loc[SESSION, "Adj Close"] = float("nan")
                if self.mode == "gap":
                    out.loc["2024-06-18", "Adj Close"] = float("nan")
            if self.mode == "both" and symbol == "GLD":
                out.loc[SESSION, "Stock Splits"] = 2
            if symbol == "GLD" and self.mode == "absent_actions":
                out = out.drop(pd.Timestamp(SESSION))
            if symbol == "GLD" and self.mode == "unknown_actions":
                out.loc[SESSION, "Dividends"] = float("nan")
            return out

        construct = cms._construct
        def finish(*args):
            result = construct(*args)
            for rec in result["sources"].values():
                rec["retrieved_at"] = AS_OF.isoformat()
            return dict(result, refreshed_at=AS_OF.isoformat())

        with patch.object(cms, "datetime", Clock), patch.object(cms, "_construct", side_effect=finish), \
                patch("yfinance.download", side_effect=quotes), \
                patch.object(src, "_yahoo_explicit_null", return_value=True) as evidence:
            self.mode = "terminal"
            snap = cms.refresh_market_state()
            self.assertEqual(snap["sample_date"], previous)
            self.assertEqual(src.instant(snap["information_cutoff_at"]), src.instant(prior["Yahoo:GLD"]["eligible_at"]))
            self.assertEqual(snap["sources"]["FRED:EFFR"]["observation_periods"], ["2024-07-01"])
            self.assertEqual(snap["sources"]["Yahoo:CL=F"]["window_end"], "2024-07-01")
            self.assertEqual(snap["sources"]["Yahoo:GLD"]["window_end"], previous)
            self.assertAlmostEqual(snap["state_features"]["sp500_return_5d_pct"],
                                   100*(days.index(previous)+1)/(days.index(previous)-4)-100)
            proof = snap["sources"]["Yahoo:GLD"]["session_fallback"]
            self.assertEqual(proof["invoked_at"], AS_OF.isoformat())
            self.assertEqual(proof["unavailable_observation_period"], SESSION)
            self.assertTrue(all(src.instant(s["retrieved_at"]) >= AS_OF for s in snap["sources"].values()))
            cms.validate_market_state_snapshot(json.loads(json.dumps(snap, allow_nan=False)))
            for field in ("fred_realtime_date", "fred_latest_update_at", "fred_archived_metadata_verified"):
                bad = deepcopy(snap)
                del bad["sources"]["FRED:EFFR"][field]
                with self.subTest(field=field), self.assertRaises(src.MarketStateRefreshError):
                    cms.validate_market_state_snapshot(bad)
            for change in ("session_distance", "unavailable_observation_period", "latest_completed_cutoff_at"):
                bad = deepcopy(snap)
                bad["sources"]["Yahoo:GLD"]["session_fallback"][change] = "invalid"
                with self.assertRaises(src.MarketStateRefreshError):
                    cms.validate_market_state_snapshot(bad)
            evidence.assert_called_once_with("Yahoo:GLD", SESSION)
            self.mode = "complete"
            recovered = cms.refresh_market_state()
            self.assertEqual(recovered["sample_date"], SESSION)
            self.assertNotIn("session_fallback", recovered["sources"]["Yahoo:GLD"])
            self.assertFalse(recovered["warnings"])
            evidence.assert_called_once()
            for mode, code in (("gap", "INCOMPLETE_WINDOW"), ("unverified", "INCOMPLETE_WINDOW"),
                               ("outage", "SOURCE_INVALID_OR_UNAVAILABLE"),
                               ("failed", "SOURCE_INVALID_OR_UNAVAILABLE"),
                               ("both", "SOURCE_INVALID_OR_UNAVAILABLE"),
                               ("absent_actions", "SOURCE_INVALID_OR_UNAVAILABLE"),
                               ("unknown_actions", "SOURCE_INVALID_OR_UNAVAILABLE")):
                self.mode = mode
                evidence.reset_mock()
                evidence.return_value = mode != "unverified"
                with self.subTest(mode=mode), self.assertRaisesRegex(src.MarketStateRefreshError, code):
                    cms.refresh_market_state()
                self.assertEqual(evidence.call_count, int(mode not in ("gap", "outage")))

    def test_automatic_monthly_rules_rechecked_and_fail_on_delayed_vintage(self):
        del self.rules["ALFRED:CPIAUCSL"]
        calendar = dict(count=2, release_dates=[dict(date=date_, release_id=10)
                        for date_ in ("2024-06-07", SESSION)])
        first = dict(date="2024-05-01", realtime_start="2024-06-07", value="120")
        with patch.object(src, "request_fred_json", return_value=calendar) as scheduled, \
                patch.object(src, "_fred_request", return_value=dict(observations=[first])) as obs:
            rule = src.resolve_schedule(AS_OF, self.doc).rules["ALFRED:CPIAUCSL"]
            self.assertEqual(rule["release_date"], "2024-06-07")
            self.assertTrue(rule["eligible_at"].startswith("2024-06-10"))
            self.assertEqual(obs.call_args.kwargs["realtime_end"], "2024-06-07")
            first["realtime_start"] = "2024-06-06"
            with self.assertRaisesRegex(src.MarketStateRefreshError, "TIMING_UNVERIFIED"):
                src.resolve_schedule(AS_OF, self.doc)
            self.assertEqual(scheduled.call_count, 2)

    def test_missing_bars_prints_vintages_denominators_and_provider_failures(self):
        for mode in ("gap","short","stale","revision","denominator","failed"):
            with self.subTest(mode=mode):
                self.mode = mode
                with self.assertRaises(src.MarketStateRefreshError) as cm:
                    self.refresh()
                self.assertTrue(cm.exception.sources)
                self.assertNotIn("credential-never-echo", str(cm.exception))
                self.assertFalse(self.scratch.exists())

    def test_naive_and_future_instants(self):
        for t in (datetime(2024,1,1), datetime.max.replace(tzinfo=UTC)):
            with self.assertRaisesRegex(src.MarketStateRefreshError,"INVALID_AS_OF"):
                self.refresh(t)

    def test_snapshot_fails_closed(self):
        snapshot = self.refresh()
        name = cms.STATE_KEYS[0]
        changes = [(("state_features", name), v) for v in (None, True, "1", float("inf"), float("nan"))]
        changes += [(("state_features","unexpected"),1), (("information_cutoff_at",), "2024-07-03"),
                    (("sources",), {}), (("refreshed_at",),"2024-07-02T12:00:00Z")]
        for path, val in changes:
            with self.subTest(path=path, val=val):
                bad = deepcopy(snapshot)
                parent = bad if len(path)==1 else bad[path[0]]
                parent[path[-1]] = val
                with self.assertRaises(src.MarketStateRefreshError):
                    cms.validate_market_state_snapshot(bad)
        del snapshot["state_features"][name]
        with self.assertRaises(src.MarketStateRefreshError):
            cms.validate_market_state_snapshot(snapshot)

    def test_stored_cutoff_chronology_and_derived_features(self):
        s = json.loads(json.dumps(self.refresh(), sort_keys=True, allow_nan=False))
        cms.validate_market_state_snapshot(s)
        for field, value in (("information_cutoff_at", SESSION+"T18:00:00Z"),
                             ("refreshed_at", "2099-01-01T00:00:00Z")):
            with self.subTest(field=field), self.assertRaises(src.MarketStateRefreshError):
                cms.validate_market_state_snapshot(dict(s, **{field:value}))
        holiday = {k:"2024-07-04" for k in ("sample_date","state_cutoff_date")}
        with self.assertRaises(src.MarketStateRefreshError):
            cms.validate_market_state_snapshot(dict(s, **holiday, information_cutoff_at="2024-07-04T20:00:00Z"))
        for field, value in (("retrieved_at","2024-07-03T16:59:59Z"),("published_at","2024-07-03T17:00:01Z")):
            bad = deepcopy(s)
            bad["sources"]["Yahoo:GLD"][field] = value
            with self.subTest(field=field), self.assertRaises(src.MarketStateRefreshError):
                cms.validate_market_state_snapshot(bad)
        s["state_features"]["yield_curve_slope_10y_2y_pct_points"] += .001
        with self.assertRaises(src.MarketStateRefreshError):
            cms.validate_market_state_snapshot(s)

    def test_stored_gdp_warning_is_required_exactly_when_corrected(self):
        s = self.refresh()
        s["sources"][src.GDP].update(workbook_reported_date="2024-03-31", date_corroboration="Fixture")
        with self.assertRaises(src.MarketStateRefreshError):
            cms.validate_market_state_snapshot(s)
        s["warnings"].append(cms.GDP_CORRECTION.copy())
        cms.validate_market_state_snapshot(json.loads(json.dumps(s, sort_keys=True)))
        del s["sources"][src.GDP]["workbook_reported_date"]
        with self.assertRaises(src.MarketStateRefreshError):
            cms.validate_market_state_snapshot(s)

    def test_fred_archive_response_must_match_requested_vintage(self):
        for field in ("header", "row", "missing", "late", "missing_metadata"):
            def provider(url, params=None, **kwargs):
                resp = self.http(url, params=params, **kwargs)
                if params and params.get("series_id") == "EFFR":
                    payload = resp.json()
                    if "seriess" in payload:
                        if field == "late":
                            payload["seriess"][0]["last_updated"] = SESSION+"T17:01:00Z"
                        if field == "missing_metadata":
                            del payload["seriess"][0]["realtime_start"]
                    elif field == "header":
                        payload["realtime_start"] = "2024-07-01"
                    elif field == "row":
                        payload["observations"][0]["realtime_end"] = "2024-07-04"
                    elif field == "missing":
                        del payload["observations"][0]["realtime_start"]
                    return Mock(json=lambda:payload)
                return resp
            with self.subTest(field=field), patch("requests.get",side_effect=provider), self.assertRaises(src.MarketStateRefreshError):
                self.refresh()

    def test_yahoo_chart_requires_explicit_null_on_requested_local_date(self):
        period = "2024-07-03"
        meta = dict(symbol="GLD", dataGranularity="1d", exchangeTimezoneName="America/New_York")
        stamps = [int(src.instant(d+"T14:00:00Z").timestamp()) for d in ("2024-07-02", period)]
        for case in ("null","printed","omitted","wrong_date","wrong_symbol","wrong_zone","bad_arrays","interior"):
            dates, vals, metadata = stamps.copy(), [99., None], meta.copy()
            if case=="printed": vals[-1]=100.
            if case=="omitted": dates.pop(); vals.pop()
            if case=="wrong_date": dates[-1]+=86400
            if case=="wrong_symbol": metadata["symbol"]="OTHER"
            if case=="wrong_zone": metadata["exchangeTimezoneName"]="not-a-zone"
            if case=="bad_arrays": vals.pop()
            if case=="interior": vals=[None,100.]
            row=dict(meta=metadata,timestamp=dates,indicators={"adjclose":[{"adjclose":vals}]})
            with self.subTest(case=case), patch("requests.get",return_value=Mock(json=lambda:dict(chart=dict(error=None,result=[row])))):
                if case in ("wrong_symbol","bad_arrays","wrong_zone"):
                    with self.assertRaises((ValueError,KeyError)):
                        src._yahoo_explicit_null("Yahoo:GLD",period)
                else:
                    self.assertEqual(src._yahoo_explicit_null("Yahoo:GLD",period),case=="null")

    def test_packaging_is_opt_in(self):
        path = Path(__file__).resolve().parents[2] / "pyproject.toml"
        config = tomllib.loads(path.read_text())
        self.assertIn("scenario_modeling.src.downloaders", config["tool"]["setuptools"]["packages"]["find"]["include"])
        self.assertIn("refresh", config["project"]["optional-dependencies"])
        self.assertFalse(any("yfinance" in x for x in config["project"]["dependencies"]))

    def test_fresh_import_is_offline_and_does_not_load_models(self):
        code = """
import sys
import platform
platform.uname()  # Cache the stdlib's Windows OS-version shell probe before guarding imports.
def guard(event, args):
    if event in ('socket.connect', 'socket.getaddrinfo', 'subprocess.Popen'):
        raise RuntimeError('Unexpected network or worker at import')
    if event == 'import' and args[0].split('.')[0] in ('sklearn', 'xgboost', 'joblib'):
        raise RuntimeError('Unexpected modeling dependency at import')
sys.addaudithook(guard)
from scenario_modeling.src.current_market_state import refresh_market_state
"""
        subprocess.run([sys.executable, "-B", "-c", code], check=True, timeout=30,
                       cwd=Path(__file__).resolve().parents[2])

    def test_refuses_temp_inside_protected_data_before_creating_scratch(self):
        with patch.object(cms, "gettempdir", return_value=str(cms.DATA_ROOT)):
            with self.assertRaisesRegex(src.MarketStateRefreshError, "UNSAFE_STORAGE"):
                self.refresh()
        self.quote.assert_not_called()

    def test_shared_historical_defaults_on_synthetic_files(self):
        plan = src.resolve_schedule(AS_OF, self.doc)
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source_info, releases = src.fetch_state_inputs(root, plan)
            snapshot = cms._construct(root, plan, source_info, releases)
            # Historical provenance normally formats project-relative paths.
            # Only substitute that formatter for this external fixture location.
            with patch("scenario_modeling.src.state_features.relative_path", str), patch(
                    "scenario_modeling.src.feature_sources.relative_path", str):
                historical, audit, *_ = cms.build_state_for_cutoffs(
                    pd.DataFrame([dict(sample_date="2024-07-05", state_cutoff_date=SESSION)]), raw_root=root)
            self.assertEqual(historical.shape, (1, 48))
            self.assertEqual(audit.iloc[0]["sample_date"], "2024-07-05")
            self.assertIn("oil_volatility_20d_annualized_pct", historical)
            for k in cms.STATE_KEYS:
                self.assertEqual(snapshot["state_features"][k], historical.iloc[0][k], k)

    def test_callable_bundle_on_synthetic_custom_states(self):
        from scenario_modeling.src.scenario_runtime import load_scenario_model_bundle
        path = Path(__file__).resolve().parents[1] / "artifacts/scenario_playground_ridge/v1.0.0"
        if not path.is_dir():
            self.skipTest("Separate Ridge bundle not installed")
        engine = load_scenario_model_bundle(path)
        snapshot = self.refresh()
        shocks = dict.fromkeys(engine.scenario_input_names, 0.)
        shocks["vix_change_points"] = 2.
        state = snapshot["state_features"].copy()
        def predict():
            return engine.predict(shocks, current_state=state, state_sample_date=SESSION,
                                  state_cutoff_date=SESSION, diagnostic_as_of_date=SESSION)["targets"]
        first = predict()
        state["vix_level_points"] += 5
        second = predict()
        self.assertEqual(len(first), 12)
        self.assertTrue(any(abs(first[k]["baseline_prediction"]-second[k]["baseline_prediction"]) > 1e-9
                            for k in first))
        for k in first:
            self.assertTrue(all(math.isfinite(first[k][n]) for n in
                                ("baseline_prediction", "scenario_prediction", "incremental_scenario_effect")))
            self.assertAlmostEqual(first[k]["incremental_scenario_effect"],
                                   second[k]["incremental_scenario_effect"], places=9)
