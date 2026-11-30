"""Focused offline tests for live timing; no frozen data or providers required."""
from datetime import UTC, date, datetime, timedelta
import unittest
from unittest.mock import patch

import pandas as pd

from scenario_modeling.src import current_state_sources as sources
from scenario_modeling.src import current_state_timing as timing


class AutomaticTimingTests(unittest.TestCase):
    def test_holiday_and_shortened_close(self):
        equity = timing._calendar("NYSE", date(2026, 11, 24), date(2026, 11, 30))
        self.assertNotIn(pd.Timestamp("2026-11-26"), equity.index)
        self.assertEqual(equity.loc["2026-11-27"].isoformat(), "2026-11-27T18:00:00+00:00")
        before = datetime(2026, 11, 27, 17, 59, tzinfo=UTC)
        self.assertEqual(equity.loc[equity <= before].index[-1].date(), date(2026, 11, 25))

    def test_exchange_specific_windows_do_not_use_incomplete_bars(self):
        start, end = date(2025, 7, 1), date(2026, 11, 30)
        equity = timing._calendar("NYSE", start, end)
        cutoff = equity.loc["2026-11-27"].to_pydatetime()
        rules = {key: timing._quote_rule(key, equity, cutoff, start, end) for key in sources.YAHOO}
        self.assertEqual(rules["Yahoo:^GSPC"]["expected_period"], "2026-11-27")
        for key in ("Yahoo:CL=F", "Yahoo:DX-Y.NYB"):
            self.assertEqual(rules[key]["expected_period"], "2026-11-25")
            self.assertNotIn("2026-11-27", rules[key]["optional_completed_bars"])
            self.assertEqual(len(rules[key]["expected_bars"]), 253)
        self.assertIn("2026-11-26", rules["Yahoo:CL=F"]["optional_completed_bars"])

    def test_fred_next_session_and_post_cutoff_revisions(self):
        start, end = date(2026, 10, 20), date(2026, 11, 30)
        equity = timing._calendar("NYSE", start, end)
        cutoff = equity.loc["2026-11-25"].to_pydatetime()
        with patch.object(timing, "_fred_updated", side_effect=[cutoff + timedelta(minutes=1), cutoff - timedelta(days=1)]):
            dgs = timing._daily_rule("DGS10", cutoff, equity, end)
            self.assertEqual(dgs["expected_period"], "2026-11-23")
            self.assertEqual(dgs["fred_vintage"], "2026-11-24")
        friday = equity.loc["2026-11-27"].to_pydatetime()
        with patch.object(timing, "_fred_updated", return_value=friday - timedelta(hours=1)):
            effr = timing._daily_rule("EFFR", friday, equity, end)
            self.assertEqual(effr["expected_period"], "2026-11-25")
            self.assertEqual(effr["fred_vintage"], "2026-11-27")
        self.assertIn(date(2026, 7, 3), timing._fed_days(date(2026, 7, 2), date(2026, 7, 6)))

    def test_prior_session_uses_dated_fred_metadata_and_rejects_late_archives(self):
        start, end = date(2026, 10, 20), date(2026, 11, 30)
        equity = timing._calendar("NYSE", start, end)
        cutoff = equity.loc["2026-11-24"].to_pydatetime()
        with patch.object(timing, "_fred_updated", return_value=cutoff - timedelta(hours=6)) as updated:
            rule = timing._daily_rule("EFFR", cutoff, equity, end)
            updated.assert_called_once_with("EFFR", vintage="2026-11-24")
            self.assertEqual(rule["expected_period"], "2026-11-23")
            self.assertEqual(rule["fred_vintage"], "2026-11-24")
        with patch.object(timing, "_fred_updated", return_value=cutoff + timedelta(minutes=1)):
            with self.assertRaisesRegex(ValueError, "was not available"):
                timing._daily_rule("EFFR", cutoff, equity, end)

    def test_gdp_requires_confirmed_advance_date_and_next_equity_session(self):
        closes = [datetime(2026, 10, d, 20, tzinfo=UTC) for d in (29, 30)]
        path = "/news/2026/gdp-advance-estimate-3rd-quarter-2026"
        schedule = ('<tr><td><div class="release-date">October 29</div></td>'
                    '<td>GDP (Advance Estimate), 3rd Quarter 2026</td>'
                    f'<td><a href="{path}">View</a></td></tr>')
        release = "EMBARGOED UNTIL RELEASE AT 8:30 a.m. EDT, Thursday, October 29, 2026"
        with patch.object(timing, "_web_page", side_effect=[schedule, release]):
            rule = timing._gdp_rule(closes, closes[-1])
            self.assertEqual(rule["expected_period"], "2026-Q3")
            self.assertEqual(rule["release_date"], "2026-10-29")
            self.assertEqual(rule["eligible_at"], closes[-1].isoformat())
            self.assertTrue(rule["require_gdp_initial"])
        with patch.object(timing, "_web_page", side_effect=[schedule, release.replace("29", "28")]):
            with self.assertRaisesRegex(ValueError, "does not confirm"):
                timing._gdp_rule(closes, closes[-1])

    def test_nov24_archive_is_independent_of_invocation_and_path(self):
        cutoff = datetime(2026,11,24,21,tzinfo=UTC)
        morning = sources.instant("2026-11-25T14:05:00Z")
        evening = sources.instant("2026-11-25T23:00:00Z")
        def updated(series, *, vintage=None):
            # Undated metadata on the morning of Nov 25 would refer to a newer publication.
            return sources.instant("2026-11-24T14:03:26Z" if vintage=="2026-11-24" else "2026-11-25T14:04:00Z")
        class Clock(datetime):
            @classmethod
            def now(cls,tz=None):
                return invocation
        with patch.object(timing,"_fred_updated",side_effect=updated) as meta, patch.object(timing,"datetime",Clock), \
                patch.object(timing,"FRED",("EFFR",)), patch.object(timing,"YAHOO",{}), \
                patch.object(timing,"ALFRED",()), patch.object(timing,"_gdp_rule",return_value={}):
            plans = []
            for invocation,previous in ((morning,False),(evening,True)):
                plans.append(timing.automatic_schedule_document(invocation,previous=previous)["by_session"]["2026-11-24"]["FRED:EFFR"])
            normal,prior = plans
        self.assertEqual(normal,prior)
        self.assertEqual((normal["expected_period"],normal["fred_vintage"]),("2026-11-23","2026-11-24"))
        self.assertEqual([c.kwargs for c in meta.call_args_list],[{"vintage":"2026-11-24"}]*2)

    def test_january_gdp_observation_and_release_windows_are_distinct(self):
        closes = [datetime(2026,10,30,20,tzinfo=UTC),datetime(2027,1,4,21,tzinfo=UTC)]
        def initial(series, **params):
            self.assertEqual(params["observation_start"],"2026-07-01")
            self.assertGreater(params["realtime_start"],"2026-07-01")
            self.assertEqual(params["realtime_end"],"2027-01-03")
            return dict(observations=[dict(date="2026-07-01",realtime_start="2026-10-29"),
                                      dict(date="2026-10-01",realtime_start="2027-01-28")])
        schedule = "GDP (Advance Estimate)"
        announcement = "EMBARGOED UNTIL RELEASE AT 8:30 a.m. EDT, Thursday, October 29, 2026"
        with patch.object(timing,"_fred_request",side_effect=initial), patch.object(
                timing,"_web_page",side_effect=[schedule,announcement]) as pages:
            r = timing._gdp_rule(closes,closes[-1])
        self.assertEqual((r["expected_period"],r["release_date"]),("2026-Q3","2026-10-29"))
        self.assertEqual(r["eligible_at"],closes[0].isoformat())
        self.assertTrue(r["require_gdp_initial"])
        self.assertIn("gdp-advance-estimate-3rd-quarter-2026",pages.call_args.args[0])

    def test_gdp_quarter_switches_only_after_release_session(self):
        def entry(quarter, when):
            link = f"/news/2026/gdp-advance-estimate-{quarter}-quarter-2026"
            return (f'<tr><td><div class="release-date">{when}</div></td>'
                    f'<td>GDP (Advance Estimate), {quarter} Quarter 2026</td>'
                    f'<td><a href="{link}">View</a></td></tr>')
        schedule = entry("2nd","July 30") + entry("3rd","October 29")
        closes = [sources.instant(d+"T20:00:00Z") for d in ("2026-07-31","2026-10-29","2026-10-30")]
        for cutoff,period,release,eligible in ((closes[1],"2026-Q2","July 30",closes[0]),
                                               (closes[2],"2026-Q3","October 29",closes[2])):
            announcement = f"EMBARGOED UNTIL RELEASE AT 8:30 a.m. EDT, Thursday, {release}, 2026"
            with self.subTest(period=period), patch.object(timing,"_web_page",side_effect=[schedule,announcement]):
                rule = timing._gdp_rule(closes,cutoff)
                self.assertEqual(rule["expected_period"],period)
                self.assertEqual(rule["eligible_at"],eligible.isoformat())

    def test_missing_evidence_fails_closed(self):
        with patch.object(timing, "_calendar", side_effect=ValueError("unavailable")):
            with self.assertRaisesRegex(sources.MarketStateRefreshError, "TIMING_UNVERIFIED"):
                timing.automatic_schedule_document(datetime.now(UTC))
