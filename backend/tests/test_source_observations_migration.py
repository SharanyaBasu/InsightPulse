"""Offline migration guards and no-DDL ordinary ingestion regression tests."""
from unittest.mock import MagicMock, Mock
import os
from pathlib import Path
import subprocess
import sys

import pandas as pd
import pytest
from sqlalchemy import create_engine, event, inspect
from sqlalchemy.orm import Session

from models import MacroData, CryptoQuote, EquityQuote
from scripts import migrate_source_observations as migration
from services.dashboard_errors import DashboardDataError
from services.ingestion_service import ingest_macro_data, ingest_crypto_quotes, ingest_equity_quotes
from services.ingestion_validation import MACRO_COLUMNS


def test_migration_rejects_sqlite_before_any_connection():
    engine = create_engine("sqlite://")
    try:
        with pytest.raises(migration.MigrationError, match="verified InsightPulse"):
            migration.run(engine, apply=True, confirm_database="postgres")
    finally:
        engine.dispose()


@pytest.mark.parametrize("schema", ["other", "public; DROP TABLE x", "dashboard_accept_public", ""])
def test_schema_names_are_bounded(schema):
    with pytest.raises(migration.MigrationError):
        migration._schema(schema)


def test_missing_table_fails_before_replacement_and_never_issues_ddl():
    engine = create_engine("sqlite://")
    MacroData.__table__.create(engine)
    statements = []
    event.listen(engine, "before_cursor_execute", lambda c, cur, sql, *args: statements.append(sql.upper()))
    frame = pd.DataFrame({key: [1.0] for key in MACRO_COLUMNS}, index=pd.date_range("2026-01-01", periods=1))
    try:
        with Session(engine) as db, pytest.raises(DashboardDataError):
            ingest_macro_data(db, frame)
        assert not inspect(engine).has_table("source_observations")
        assert not any("CREATE TABLE" in sql or "DELETE FROM MACRO_DATA" in sql for sql in statements)
    finally:
        engine.dispose()


def test_migration_scope_is_one_table_and_browser_restrictions():
    sql = migration.SQL_PATH.read_text(encoding="utf-8")
    assert sql.count("CREATE TABLE ") == 1 and "CREATE TABLE public.source_observations" in sql
    assert "metric varchar PRIMARY KEY" in sql and "observed_on date NOT NULL" in sql
    assert "ENABLE ROW LEVEL SECURITY" in sql and "REVOKE ALL" in sql
    assert "scenario_market_state_snapshots" not in sql
    assert "ALTER ROLE" not in sql and "CREATE ROLE" not in sql


def test_existing_table_is_verified_not_repaired(monkeypatch):
    engine = MagicMock()
    engine.url.database = "postgres"
    connection = engine.connect.return_value.__enter__.return_value
    connection.execute.return_value.scalar_one.return_value = True
    monkeypatch.setattr(migration, "verify_target", lambda _: None)
    monkeypatch.setattr(migration, "inspect", lambda _: Mock(has_table=lambda *a, **kw: True))
    monkeypatch.setattr(migration, "verify_schema", Mock(side_effect=migration.MigrationError("incompatible")))
    with pytest.raises(migration.MigrationError, match="incompatible"):
        migration.run(engine, apply=True, confirm_database="postgres")
    connection.connection.cursor.assert_not_called()


@pytest.mark.parametrize("kind", ["crypto", "equity"])
def test_new_quotes_require_usable_price_without_requiring_optional_fields(kind):
    engine = create_engine("sqlite://")
    model, ingest = (CryptoQuote, ingest_crypto_quotes) if kind == "crypto" else (EquityQuote, ingest_equity_quotes)
    model.__table__.create(engine)
    try:
        with Session(engine) as db:
            db.add(model(symbol="EXISTING", price=100.0))
            db.commit()
            with pytest.raises(DashboardDataError):
                ingest(db, [{"price": None}])
            assert db.query(model).one().price == 100.0
    finally:
        engine.dispose()


def test_coingecko_partial_requested_universe_is_rejected(monkeypatch):
    from providers import coingecko_provider
    monkeypatch.setenv("COINGECKO_API_KEY", "synthetic")
    response = Mock(json=lambda: [{"id": "bitcoin", "current_price": 100.0}])
    monkeypatch.setattr(coingecko_provider.requests, "get", lambda *a, **kw: response)
    with pytest.raises(DashboardDataError):
        coingecko_provider.fetch_crypto_quotes()


@pytest.mark.parametrize("problem", ["column", "type", "nullable", "default", "primary_key", "index", "rls"])
def test_schema_verifier_rejects_incompatible_existing_tables(monkeypatch, problem):
    from sqlalchemy.dialects.postgresql import dialect, VARCHAR, DATE, INTEGER
    columns = [dict(name="metric", type=VARCHAR(), nullable=False, default=None),
               dict(name="observed_on", type=DATE(), nullable=False, default=None)]
    if problem == "column": columns.pop()
    elif problem == "type": columns[0]["type"] = INTEGER()
    elif problem == "nullable": columns[1]["nullable"] = True
    elif problem == "default": columns[0]["default"] = "'unsafe'"
    inspector = Mock()
    inspector.has_table.return_value = True
    inspector.get_columns.return_value = columns
    inspector.get_pk_constraint.return_value = {"constrained_columns": [] if problem == "primary_key" else ["metric"]}
    inspector.get_indexes.return_value = [{"name": "unexpected"}] if problem == "index" else []
    for name in ("get_foreign_keys", "get_check_constraints", "get_unique_constraints"):
        getattr(inspector, name).return_value = []
    monkeypatch.setattr(migration, "inspect", lambda _: inspector)
    connection = Mock(dialect=dialect())
    connection.execute.return_value.scalar_one.return_value = False
    with pytest.raises(migration.MigrationError):
        migration.verify_schema(connection)
    connection.exec_driver_sql.assert_not_called()


@pytest.mark.parametrize("module",["scripts.migrate_scenario_state","scripts.migrate_source_observations"])
def test_migration_cli_configuration_failure_never_echoes_connection_parameters(module):
    sentinel="synthetic-port-sentinel"
    result=subprocess.run([sys.executable,"-B","-m",module,"--check"],
        cwd=Path(__file__).resolve().parents[1],capture_output=True,text=True,timeout=30,
        env=dict(os.environ,PYTHON_DOTENV_DISABLED="1",DATABASE_URL=
                 "postgresql://testuser:synthetic@localhost:"+sentinel+"/test"))
    assert result.returncode==1 and not result.stderr
    assert sentinel not in result.stdout and "postgresql://" not in result.stdout
