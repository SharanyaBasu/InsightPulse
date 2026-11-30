"""Operational progress/freshness checks; no feature or serving-policy changes."""
from datetime import UTC, datetime, time, timedelta

from sqlalchemy import func, select

from models import ScenarioMarketStateSnapshot as Row
from scenario_modeling.src.current_market_state import IDENTITY
from scenario_modeling.src.current_state_sources import NY
from scenario_modeling.src.current_state_timing import _calendar
from services import scenario_state_service as service
from services.scenario_state_store import get_latest_compatible_snapshot


def scheduled_session(now):
    """20 ET through 06 ET next day permits bounded delayed-job recovery."""
    local = now.astimezone(NY)
    if 6 <= local.hour < 20:
        return None, "OUTSIDE_ET_REFRESH_WINDOW"
    day = local.date() - timedelta(days=1) if local.hour < 6 else local.date()
    closes = _calendar("NYSE", day, day)
    if closes.empty:
        return None, "NON_TRADING_DAY"
    return closes.iloc[0].to_pydatetime(), None


def inspect_freshness(*, now, session_factory=None):
    """Read the actual cutoff, including expired rows; never refresh or write.

    One missed opportunity is reported immediately, but gets until 06 ET the
    next day for retries. Two misses or serving expiry require attention now.
    Repeated rows at one cutoff expose unchanged refreshes, not improved age.
    """
    if now.utcoffset() is None:
        raise ValueError("Timezone required")
    factory = session_factory or service.SessionLocal
    try:
        with factory() as db:
            row = get_latest_compatible_snapshot(db)
            if row is None:
                return dict(health="MISSING", attention_required=True, serving_available=False,
                            information_cutoff_at=None, snapshots_at_cutoff=0)
            snapshot = row.snapshot
            cutoff = datetime.fromisoformat(snapshot["information_cutoff_at"])
            count = db.scalar(select(func.count()).select_from(Row).where(
                *(getattr(Row, key) == value for key, value in IDENTITY.items()),
                Row.information_cutoff_at == row.information_cutoff_at))
            ident = row.snapshot_id
        configured = service.ServingPolicy.configured()
        # Respect stricter serving configuration; monitoring never relaxes the
        # approved two-session/seven-day limits even if an operator misconfigures
        # a more permissive API policy.
        policy = service.ServingPolicy(max_session_lag=min(configured.max_session_lag, 2),
                                       max_age_days=min(configured.max_age_days, 7))
        age = service.serving_age(snapshot, now=now, policy=policy)
        serving = True
    except service.StateUnavailableError as exc:
        if exc.code not in ("EXPIRED_SESSION_AGE", "EXPIRED_CALENDAR_AGE"):
            return dict(health="INVALID", attention_required=True, serving_available=False,
                        information_cutoff_at=None)
        serving = False
        age = dict(serving_age_seconds=(now - cutoff).total_seconds())
    except Exception:
        return dict(health="UNAVAILABLE", attention_required=True, serving_available=False,
                    information_cutoff_at=None)

    local = now.astimezone(NY)
    closes = _calendar("NYSE", min(cutoff.astimezone(NY).date(), local.date() - timedelta(days=35)), local.date())
    completed = closes[closes <= now]
    # Refresh opportunities are session dates at 20 ET, not calendar weekdays.
    due = [close for close in completed if datetime.combine(close.astimezone(NY).date(), time(20), NY) <= now]
    expected = max(due)
    missed = sum(close > cutoff for close in due)
    deadline = datetime.combine(expected.astimezone(NY).date() + timedelta(days=1), time(6), NY)
    attention = not serving or missed >= 2 or (missed > 0 and now >= deadline)
    return dict(health="STALE" if not serving else "BEHIND" if missed else "CURRENT",
                serving_available=serving, attention_required=attention,
                information_cutoff_at=cutoff.isoformat(), snapshot_id=ident,
                snapshots_at_cutoff=count, expected_information_cutoff_at=expected.isoformat(),
                missed_refresh_opportunities=missed,
                completed_session_lag=int((completed > cutoff).sum()),
                serving_age_seconds=age["serving_age_seconds"],
                retry_deadline_at=deadline.isoformat(), max_session_lag=policy.max_session_lag,
                max_age_days=policy.max_age_days)


def run_operation(*, now=None, scheduled=False, check_only=False, session_factory=None):
    """Return a sanitized JSON receipt and exit code: 0 OK, 1 error, 2 attention."""
    # An explicit instant freezes the test clock. Operational refreshes re-read
    # the wall clock after retrieval, so their refresh timestamp is not "future".
    clock = (lambda: now) if now is not None else (lambda: datetime.now(UTC))
    now = clock()
    before = inspect_freshness(now=now, session_factory=session_factory)
    if before["health"] == "UNAVAILABLE":
        return dict(status="FAILED", code="STORAGE_OR_VALIDATION_FAILED", freshness=before), 1
    if check_only:
        return dict(status="FRESHNESS_CHECK", freshness=before), 2 if before["attention_required"] else 0
    target, reason = scheduled_session(now) if scheduled else (None, None)
    if reason:
        return dict(status="SKIPPED", reason=reason, freshness=before), 2 if before["attention_required"] else 0
    # Manual refreshes also avoid providers when the latest completed close is
    # already stored. Before today's close, this may be the preceding session.
    latest = _calendar("NYSE", now.astimezone(NY).date() - timedelta(days=15), now.astimezone(NY).date())
    target = target or latest[latest <= now].iloc[-1].to_pydatetime()
    if before["information_cutoff_at"] and datetime.fromisoformat(before["information_cutoff_at"]) >= target:
        return dict(status="ALREADY_CURRENT", freshness=before), 2 if before["attention_required"] else 0
    try:
        receipt = service.refresh_and_store(session_factory=session_factory)
    except service.StateRefreshOperationError as exc:
        code = exc.code if exc.code in {"PROVIDER_OR_CONSTRUCTION_FAILED", "VALIDATION_FAILED", "PERSISTENCE_FAILED"} else "REFRESH_FAILED"
        return dict(status="FAILED", code=code, freshness=before), 1
    after = inspect_freshness(now=clock(), session_factory=session_factory)
    if after["health"] in {"UNAVAILABLE", "INVALID", "MISSING"}:
        return dict(status="FAILED", code="POST_REFRESH_VERIFICATION_FAILED", freshness=after), 1
    previous = before["information_cutoff_at"]
    advanced = previous is None or datetime.fromisoformat(after["information_cutoff_at"]) > datetime.fromisoformat(previous)
    return dict(status="ADVANCED" if advanced else "UNCHANGED_CUTOFF",
                snapshot_id=receipt["snapshot_id"], previous_information_cutoff_at=previous,
                freshness=after), 2 if after["attention_required"] else 0
