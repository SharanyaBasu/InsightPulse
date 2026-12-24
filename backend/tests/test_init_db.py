"""Bootstrap must not bypass the snapshot table's explicit security migration."""
import importlib

from sqlalchemy import create_engine, create_mock_engine, inspect

import init_db
from db import Base
from models import ScenarioMarketStateSnapshot, SourceObservation


def test_import_does_not_initialize_database(monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("Import must not issue DDL")

    monkeypatch.setattr(Base.metadata, "create_all", forbidden)
    importlib.reload(init_db)


def test_postgres_bootstrap_excludes_migration_owned_snapshot_table():
    statements = []

    def capture(sql, *args, **kwargs):
        statements.append(str(sql.compile(dialect=engine.dialect)))

    engine = create_mock_engine("postgresql+psycopg2://", capture)
    init_db.initialize_database(engine)
    ddl = "\n".join(statements)
    assert "scenario_market_state_snapshots" not in ddl
    assert "source_observations" not in ddl
    assert "refresh_jobs" not in ddl and "refresh_locks" not in ddl
    for table in Base.metadata.sorted_tables:
        if table.name in {"refresh_jobs", "refresh_locks"}:
            continue
        if table not in {ScenarioMarketStateSnapshot.__table__, SourceObservation.__table__}:
            assert f"CREATE TABLE {table.name} " in ddl


def test_sqlite_bootstrap_preserves_all_legacy_tables_and_is_repeatable():
    engine = create_engine("sqlite://")
    try:
        init_db.initialize_database(engine)
        init_db.initialize_database(engine)
        expected = set(Base.metadata.tables) - {ScenarioMarketStateSnapshot.__tablename__}
        assert set(inspect(engine).get_table_names()) == expected
        assert {"refresh_jobs", "refresh_locks"} <= expected
        assert len(expected) == 11
    finally:
        engine.dispose()
