"""Tests use isolated SQLite and mocked providers, never developer credentials."""
import os
import socket

import pytest

# Set before test modules import db/app or load .env.
os.environ['PYTHON_DOTENV_DISABLED'] = '1'
os.environ['DATABASE_URL'] = 'sqlite://'


@pytest.fixture(autouse=True)
def forbid_external_network(monkeypatch):
    def blocked(*args, **kwargs):
        raise AssertionError('Network calls are forbidden in backend tests; mock the provider.')
    monkeypatch.setattr(socket.socket, 'connect', blocked)
    monkeypatch.setattr(socket.socket, 'connect_ex', blocked)


@pytest.fixture
def scenario_state(monkeypatch):
    """Explicit offline state for model/API tests; never developer Supabase."""
    from datetime import UTC, datetime
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import StaticPool
    from models import ScenarioMarketStateSnapshot
    from scenario_modeling.tests.test_current_market_state import RefreshTests
    from services.scenario_state_store import append_validated_snapshot
    from services import scenario_state_service
    import ridge_scenario_engine
    fixture=RefreshTests()
    fixture.setUp()
    try:
        snapshot=fixture.refresh()
    finally:
        fixture.doCleanups()
    snapshot["refreshed_at"]="2024-07-04T16:00:00+00:00"
    for record in snapshot["sources"].values():
        record["retrieved_at"]=snapshot["refreshed_at"]
    engine=create_engine("sqlite://",connect_args={"check_same_thread":False},poolclass=StaticPool)
    ScenarioMarketStateSnapshot.__table__.create(engine)
    factory=sessionmaker(bind=engine)
    with factory.begin() as db:
        ident=append_validated_snapshot(db,snapshot)
    monkeypatch.setattr(scenario_state_service,"SessionLocal",factory)
    class Clock(datetime):
        @classmethod
        def now(cls,tz=None):
            return cls(2024,7,4,16,tzinfo=UTC)
    monkeypatch.setattr(ridge_scenario_engine,"datetime",Clock)
    yield snapshot,ident,factory
    engine.dispose()
