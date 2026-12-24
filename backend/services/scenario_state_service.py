"""Independent refresh and fail-closed serving. No provider work on the read path."""
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from dataclasses import dataclass
import hashlib
import json
import os

from db import SessionLocal
from scenario_modeling.src.current_market_state import refresh_market_state, validate_market_state_snapshot, MarketStateRefreshError
from scenario_modeling.src.current_state_timing import _calendar
from scenario_modeling.src.current_state_sources import NY
from services.scenario_state_store import append_validated_snapshot, get_latest_compatible_snapshot


class StateUnavailableError(ValueError):
    def __init__(self, code):
        self.code = code
        super().__init__("Scenario market state is unavailable ("+code+"). Refresh or restore a compatible validated snapshot.")


class StateRefreshOperationError(ValueError):
    def __init__(self, code, *, sources=(), provider_code=None):
        self.code = code
        self.sources = tuple(sources)
        self.provider_code = provider_code
        super().__init__("Scenario state refresh failed ("+code+"); previous snapshots were retained.")


@dataclass(frozen=True)
class ServingPolicy:
    max_session_lag: int = 2
    max_age_days: int = 7

    def __post_init__(self):
        if type(self.max_session_lag) is not int or not 0 <= self.max_session_lag <= 10:
            raise ValueError("Invalid session lag limit")
        if type(self.max_age_days) is not int or not 1 <= self.max_age_days <= 30:
            raise ValueError("Invalid age limit")

    @classmethod
    def configured(cls):
        return cls(int(os.getenv("SCENARIO_STATE_MAX_SESSION_LAG","2")),
                   int(os.getenv("SCENARIO_STATE_MAX_AGE_DAYS","7")))


def serving_age(snapshot, *, now, policy=None):
    """Session age uses actual completed NYSE closes, not elapsed weekdays."""
    try:
        policy = policy or ServingPolicy.configured()
        if now.utcoffset() is None:
            raise ValueError("Timezone required")
        cutoff = datetime.fromisoformat(snapshot["information_cutoff_at"])
        if "refreshed_at" in snapshot and datetime.fromisoformat(snapshot["refreshed_at"]) > now:
            raise StateUnavailableError("FUTURE_REFRESH")
        age = now - cutoff
        if age < timedelta(0):
            raise StateUnavailableError("FUTURE_CUTOFF")
        if age > timedelta(days=policy.max_age_days):
            raise StateUnavailableError("EXPIRED_CALENDAR_AGE")
        closes = _calendar("NYSE",cutoff.astimezone(NY).date(),now.astimezone(NY).date())
        if cutoff not in closes.tolist():
            raise ValueError("Not an exchange close")
        completed = closes[closes <= now]
        lag = int((completed > cutoff).sum())
        if lag > policy.max_session_lag:
            raise StateUnavailableError("EXPIRED_SESSION_AGE")
        return dict(serving_age_seconds=age.total_seconds(),completed_session_lag=lag,
                    latest_completed_session_date=completed.index[-1].date().isoformat(),
                    max_session_lag=policy.max_session_lag,max_age_days=policy.max_age_days)
    except StateUnavailableError:
        raise
    except Exception:
        raise StateUnavailableError("AGE_UNVERIFIABLE") from None


def get_serving_state(*, now=None, session_factory=None, policy=None):
    """Load exactly one row; no provider calls and no embedded-state fallback."""
    now = now or datetime.now(UTC)
    factory = session_factory or SessionLocal
    try:
        with factory() as db:
            row = get_latest_compatible_snapshot(db)
            if row is None:
                raise StateUnavailableError("NO_COMPATIBLE_SNAPSHOT")
            snapshot, ident = deepcopy(row.snapshot),row.snapshot_id
        age = serving_age(snapshot,now=now,policy=policy)
        metadata = {k:snapshot[k] for k in (
            "model_version","snapshot_schema_version","feature_schema_id","sample_date",
            "state_cutoff_date","information_cutoff_at","refreshed_at","warnings")}
        return snapshot, dict(snapshot_id=ident,**metadata,**age)
    except StateUnavailableError:
        raise
    except Exception:
        raise StateUnavailableError("STORAGE_OR_VALIDATION_FAILED") from None


def refresh_and_store(*, session_factory=None):
    """Fetch before opening DB transaction. Receipt is returned only after commit."""
    try:
        snapshot = refresh_market_state()
    except MarketStateRefreshError as e:
        raise StateRefreshOperationError("PROVIDER_OR_CONSTRUCTION_FAILED",
                                         sources=e.sources,provider_code=e.code) from None
    except Exception:
        raise StateRefreshOperationError("PROVIDER_OR_CONSTRUCTION_FAILED") from None
    try:
        validate_market_state_snapshot(snapshot)
    except Exception:
        raise StateRefreshOperationError("VALIDATION_FAILED") from None
    try:
        factory = session_factory or SessionLocal
        with factory.begin() as db:
            ident = append_validated_snapshot(db,snapshot)
    except Exception:
        raise StateRefreshOperationError("PERSISTENCE_FAILED") from None
    return dict(status="COMMITTED",snapshot_id=ident,
                sample_date=snapshot["sample_date"],information_cutoff_at=snapshot["information_cutoff_at"],
                refreshed_at=snapshot["refreshed_at"],warnings=deepcopy(snapshot["warnings"]),
                state_feature_count=len(snapshot["state_features"]),source_count=len(snapshot["sources"]),
                snapshot_sha256=hashlib.sha256(json.dumps(snapshot,sort_keys=True,allow_nan=False).encode()).hexdigest())
