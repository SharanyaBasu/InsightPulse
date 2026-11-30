"""Validated snapshot persistence. Caller owns commit/rollback; no providers or DDL."""
from copy import deepcopy
from datetime import date, datetime, UTC

from sqlalchemy import select

from models import ScenarioMarketStateSnapshot
from scenario_modeling.src.current_market_state import IDENTITY, validate_market_state_snapshot


class SnapshotStorageError(ValueError):
    """Stored metadata or payload is not a trustworthy compatible snapshot."""


def _metadata(snapshot):
    return {**{k: snapshot[k] for k in IDENTITY},
            **{k: date.fromisoformat(snapshot[k]) for k in ("sample_date", "state_cutoff_date")},
            **{k: datetime.fromisoformat(snapshot[k]) for k in ("information_cutoff_at", "refreshed_at")}}


def append_validated_snapshot(db, snapshot):
    """Stage one validated, detached payload and return its ID.

    Flushes, never commits. On any persistence error the caller MUST rollback
    the transaction; no partial row can be committed from a failed flush.
    """
    payload = deepcopy(snapshot)
    validate_market_state_snapshot(payload)
    row = ScenarioMarketStateSnapshot(**_metadata(payload), snapshot=payload)
    db.add(row)
    db.flush()
    return row.snapshot_id


def get_latest_compatible_snapshot(db):
    """Return the newest compatible ORM row or None; never hide a bad newest row."""
    cls = ScenarioMarketStateSnapshot
    statement = select(cls).where(*(getattr(cls, k) == v for k, v in IDENTITY.items())).order_by(
        cls.information_cutoff_at.desc(), cls.refreshed_at.desc(), cls.snapshot_id.desc()).limit(1)
    row = db.execute(statement).scalar_one_or_none()
    if row is None:
        return None
    try:
        validate_market_state_snapshot(row.snapshot)
        for key, expected in _metadata(row.snapshot).items():
            actual = getattr(row, key)
            # SQLite drops timezone metadata; PostgreSQL must retain it.
            if isinstance(expected, datetime):
                if actual.tzinfo is None and db.get_bind().dialect.name == "sqlite":
                    actual = actual.replace(tzinfo=UTC)
            if actual != expected:
                raise ValueError("Relational metadata differs from snapshot")
    except Exception:
        raise SnapshotStorageError("Newest compatible market-state snapshot is invalid.") from None
    return row
