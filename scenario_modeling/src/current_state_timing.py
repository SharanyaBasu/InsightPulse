"""Automatic timing for the latest completed NYSE session, not a historical replay.

Calendar rules are versioned by the refresh extra. Provider releases and FRED
timestamps are fetched anew. An unavailable expected observation is an error.
"""
from datetime import UTC, date, datetime, time, timedelta
from html import unescape
import re

import pandas as pd
from pandas.tseries.holiday import USFederalHolidayCalendar
import requests

from .current_state_sources import (ALFRED, FRED, GDP, NY, YAHOO, MarketStateRefreshError,
                                    _fred_request, day, monthly_timing_rule)
from .downloaders.fred import FRED_SERIES_URL, request_fred_json


BEA_BASE = "https://www.bea.gov"
BEA_SCHEDULE = BEA_BASE + "/news/schedule/full"


def _et(d, hour=0, minute=0):
    return datetime.combine(d, time(hour, minute), NY).astimezone(UTC)


def _calendar(name, start, end):
    import pandas_market_calendars as mcal
    return mcal.get_calendar(name).schedule(start, end).market_close


def _fed_days(start, end):
    # Reserve Banks observe Sunday fixed holidays on Monday, not Saturday
    # holidays on Friday (unlike the federal-office calendar).
    holidays = set(USFederalHolidayCalendar().holidays(start, end).date)
    fixed = {(1, 1), (6, 19), (7, 4), (11, 11), (12, 25)}
    for d in tuple(holidays):
        tomorrow = d + timedelta(days=1)
        if d.weekday() == 4 and (tomorrow.month, tomorrow.day) in fixed:
            holidays.remove(d)
    return [d.date() for d in pd.bdate_range(start, end) if d.date() not in holidays]


def _rule(period, eligible, basis, **extra):
    return dict(expected_period=period.isoformat() if hasattr(period, "isoformat") else period,
                eligible_at=eligible.isoformat(), published_at=None, availability_basis=basis, **extra)


def _quote_rule(key, equity, cutoff, start, end):
    if key.endswith(("CL=F", "DX-Y.NYB")):
        # Exchange sessions constrain possible prints; on NYSE holidays
        # Yahoo does not consistently publish Globex/ICE holiday bars. Keep
        # actual holiday bars when present, never fabricate them or discard
        # them from rolling windows. Normal overlapping sessions are required.
        name = "CMEGlobex_CL" if key.endswith("CL=F") else "ICEUS"
        venues = _calendar(name, start, end)
        # The vendor daily bucket can extend past the underlying exchange's
        # close. Use the next ET midnight (not settlement or the NYSE close).
        complete = {d: _et(d.date() + timedelta(days=1)) for d in venues.index
                    if _et(d.date() + timedelta(days=1)) <= cutoff}
        required = [d for d in complete if d in equity.index]
        venue = ("CME Globex CL" if key.endswith("CL=F") else
                 "ICE US date envelope (cash index, not DX futures price)")
        basis = (f"{venue}; Yahoo daily date bucket eligible next ET midnight. "
                 "Independently scheduled non-equity holiday prints are optional.")
    else:
        complete = {d: t.to_pydatetime() for d, t in equity.items() if t <= cutoff}
        required = list(complete)
        basis = "NYSE regular close (early closes included); completed Yahoo regular-session daily bar."
    if len(required) < 253:
        raise ValueError("Calendar does not cover 253 required sessions")
    return _rule(required[-1].date(), complete[required[-1]], basis,
                 expected_bars=[d.date().isoformat() for d in required[-253:]],
                 optional_completed_bars={d.date().isoformat(): t.isoformat()
                                          for d, t in complete.items() if d not in required})


def _fred_updated(series, *, vintage=None):
    params = dict(series_id=series)
    if vintage is not None:
        params.update(realtime_start=vintage, realtime_end=vintage)
    rows = request_fred_json(FRED_SERIES_URL, params)["seriess"]
    if len(rows) != 1 or rows[0]["id"] != series:
        raise ValueError("Unverified FRED metadata")
    if vintage is not None and any(rows[0][k] != vintage for k in ("realtime_start", "realtime_end")):
        raise ValueError("FRED did not return the requested archived metadata")
    updated = datetime.fromisoformat(rows[0]["last_updated"])
    if updated.tzinfo is None:
        raise ValueError("Unverified FRED update timestamp")
    return updated.astimezone(UTC)


def _daily_rule(series, cutoff, equity, end):
    session = cutoff.astimezone(NY).date()
    previous = session - timedelta(days=1)
    # Both paths reconstruct this close, not the provider's current database.
    updated = _fred_updated(series, vintage=session.isoformat())
    vintage = session if updated <= cutoff else previous
    evidence = ("FRED series last_updated was no later than the cutoff."
                if vintage == session else "FRED update after cutoff; use the preceding date's archived vintage.")
    if vintage != session:
        updated = _fred_updated(series, vintage=vintage.isoformat())
    if updated > cutoff:
        raise ValueError("Archived FRED vintage was not available by the selected cutoff")
    evidence = "Dated archive metadata verified at the selected cutoff. " + evidence
    fed = _fed_days(session - timedelta(days=25), session + timedelta(days=10))
    if series in ("DFEDTARL", "DFEDTARU"):
        period, threshold = vintage, _et(vintage)
        cadence = "Daily effective target bound."
    elif series == "EFFR":
        # NY Fed publishes the preceding Fed business day around 09:00 ET.
        # Also require a strictly later equity session (training convention).
        period, threshold = max((d, _et(p, 9)) for d, p in zip(fed, fed[1:])
                                if d < session and _et(p, 9) <= cutoff)
        cadence = "NY Fed preceding business day's EFFR, next-equity-session eligibility."
    elif series == "VIXCLS":
        period = max(d.date() for d in equity.index if d.date() < session)
        threshold = _et(period + timedelta(days=1))
        cadence = "Prior equity session's Cboe close; no same-date close at the equity cutoff."
    else:
        # H.15 posts at 16:15 ET, with rates for the prior observation
        # business day. SIFMA and Fed business days need not coincide.
        bonds = _calendar("SIFMA_US", fed[0], end).index
        period, threshold = max((d.date(), _et(p, 16, 15)) for d in bonds
                                if (p := next((b for b in fed if b > d.date()), None))
                                and _et(p, 16, 15) <= cutoff)
        cadence = "H.15 prior bond session, next Fed publication day at 16:15 ET."
    available = max(threshold, updated)
    return _rule(period, available, f"{cadence} {evidence}",
                 fred_vintage=vintage.isoformat(), fred_last_updated=updated.isoformat(),
                 fred_archived_metadata=True)


def _web_page(url):
    for attempt in range(2):
        try:
            response = requests.get(url, timeout=15)
            response.raise_for_status()
            return response.text
        except requests.RequestException as exc:
            if attempt or (exc.response is not None and exc.response.status_code < 500
                           and exc.response.status_code != 429):
                raise


def _gdp_rule(closes, cutoff):
    session = cutoff.astimezone(NY).date()
    candidates = []
    schedule = _web_page(BEA_SCHEDULE)
    for row in re.findall(r"<tr\b[^>]*>(.*?)</tr>", schedule, re.S | re.I):
        title = re.search(r"GDP \(Advance Estimate\),\s*([1-4])(?:st|nd|rd|th) Quarter(?: and Year)?\s+(\d{4})", row)
        link = re.search(r'href="(/news/(\d{4})/gdp-advance-estimate-[a-z0-9-]+)"', row)
        when = re.search(r'class="release-date">\s*([A-Za-z]+ \d+)\s*</div>', row)
        if title and when:
            release_year = int(title[2]) + int(title[1] == "4")
            released = datetime.strptime(f"{when[1]} {release_year}", "%B %d %Y").date()
            if released < session:
                candidates.append((released, f"{title[2]}-Q{title[1]}", link[1] if link else ""))
    if not candidates and session.month in (1, 2) and "GDP (Advance Estimate)" in schedule:
        # At the year rollover the full BEA schedule can start after the
        # cutoff. Discover the prior year's last published release via ALFRED
        # and require its matching BEA archive entry below.
        start = (session - timedelta(days=145)).isoformat()
        prior_q3 = date(session.year - 1, 7, 1)
        rows = _fred_request("A191RL1Q225SBEA", output_type=4, observation_start=prior_q3.isoformat(),
                             realtime_start=start, realtime_end=(session - timedelta(days=1)).isoformat())["observations"]
        first = max((r for r in rows if prior_q3 <= day(r["date"]) <= day(r["realtime_start"]) < session),
                    key=lambda r: day(r["date"]))
        released = day(first["realtime_start"])
        q = pd.Period(first["date"], "Q")
        if q.quarter == 3 and released.year == q.year == session.year - 1:
            candidates.append((released, f"{q.year}-Q3", f"/news/{q.year}/gdp-advance-estimate-3rd-quarter-{q.year}"))
    released, period, path = max(candidates)
    if not path or (session - released).days > 125:
        raise ValueError("BEA advance release schedule is stale or latest release is not linked")
    announcement = unescape(re.sub(r"<[^>]*>", " ", _web_page(BEA_BASE + path)))
    dates = re.findall(r"EMBARGOED\s+UNTIL\s+RELEASE\s+AT[^,\n]+,\s*\w+,\s*([A-Za-z]+ \d+, \d{4})", announcement, re.I)
    if len(dates) != 1 or datetime.strptime(dates[0], "%B %d, %Y").date() != released:
        raise ValueError("BEA announcement does not confirm the scheduled release date")
    eligible = next(t for t in closes if t.astimezone(NY).date() > released)
    return _rule(period, eligible, "BEA schedule and published advance announcement; next equity close.",
                 release_date=released.isoformat(), require_gdp_initial=True,
                 release_evidence_url=BEA_BASE + path)


def automatic_schedule_document(as_of, *, previous=False):
    today = as_of.astimezone(NY).date()
    start, end = today - timedelta(days=525), today + timedelta(days=10)
    source = ()
    cutoff = as_of
    try:
        equity = _calendar("NYSE", start, end)
        closes = [t.to_pydatetime() for t in equity]
        cutoff = max(t for t in closes if t <= as_of)
        if any(t <= datetime.now(UTC) for t in closes if t > cutoff):
            raise ValueError("Automatic mode is for the latest completed equity session only")
        if previous:
            cutoff = max(t for t in closes if t < cutoff)
        rules = {}
        for key in YAHOO:
            source = (key,)
            rules[key] = _quote_rule(key, equity, cutoff, start, end)
        for series in FRED:
            source = ("FRED:" + series,)
            rules[source[0]] = _daily_rule(series, cutoff, equity, end)
        source = (GDP,)
        rules[GDP] = _gdp_rule(closes, cutoff)
        for series in ALFRED:
            source = ("ALFRED:" + series,)
            rules[source[0]] = monthly_timing_rule(series, closes, cutoff)
        return dict(equity_closes=[t.isoformat() for t in closes],
                    by_session={cutoff.astimezone(NY).date().isoformat(): rules})
    except Exception:
        raise MarketStateRefreshError("TIMING_UNVERIFIED", source, cutoff.isoformat(),
                                      "Could not verify automatic session or publication timing.") from None
