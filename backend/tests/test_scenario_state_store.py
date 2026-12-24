"""Storage tests use fresh SQLite only; never the configured application database."""
from copy import deepcopy
from datetime import timedelta
import json

import pytest
from sqlalchemy import create_engine, select, func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from sqlalchemy.schema import CreateTable, CreateIndex
from sqlalchemy.dialects import postgresql

from models import ScenarioMarketStateSnapshot as Row
from services.scenario_state_store import append_validated_snapshot, get_latest_compatible_snapshot, SnapshotStorageError
from scripts.migrate_scenario_state import run, MigrationError, _canonical
from scenario_modeling.src.current_market_state import validate_market_state_snapshot


@pytest.fixture
def snapshot():
    from scenario_modeling.tests.test_current_market_state import RefreshTests
    fixture=RefreshTests()
    fixture.setUp()
    try:
        yield json.loads(json.dumps(fixture.refresh(),sort_keys=True,allow_nan=False))
    finally:
        fixture.doCleanups()


@pytest.fixture
def db():
    engine=create_engine("sqlite://")
    Row.__table__.create(engine)
    with Session(engine) as session:
        yield session
        session.rollback()
    engine.dispose()


def newer(snapshot):
    s=deepcopy(snapshot)
    s.update(sample_date="2024-07-05",state_cutoff_date="2024-07-05",
             information_cutoff_at="2024-07-05T20:00:00Z")
    for record in s["sources"].values():
        record["freshness"]["age_calendar_days"]+=2
    for c in s["sources"]["ALFRED:CPIAUCSL"]["calculations"].values():
        c["age_calendar_days"]+=2
    validate_market_state_snapshot(s)
    return s


def test_insert_preserves_full_json_and_detaches_input(db,snapshot):
    expected=deepcopy(snapshot)
    ident=append_validated_snapshot(db,snapshot)
    db.commit()
    snapshot["state_features"].clear()
    db.expire_all()
    row=get_latest_compatible_snapshot(db)
    assert row.snapshot_id==ident
    assert row.snapshot==expected
    assert len(row.snapshot["state_features"])==45 and len(row.snapshot["sources"])==14
    validate_market_state_snapshot(json.loads(json.dumps(row.snapshot,sort_keys=True,allow_nan=False)))


def test_invalid_never_adds_a_row(db,snapshot):
    del snapshot["state_features"]["vix_level_points"]
    with pytest.raises(ValueError):
        append_validated_snapshot(db,snapshot)
    assert db.scalar(select(func.count()).select_from(Row))==0


def test_empty_table(db):
    assert get_latest_compatible_snapshot(db) is None


def test_cutoff_precedes_completion_time_and_insert_order(db,snapshot):
    ident=append_validated_snapshot(db,newer(snapshot))
    db.commit()
    old=deepcopy(snapshot)
    from datetime import datetime
    old["refreshed_at"]=(datetime.fromisoformat(old["refreshed_at"])+timedelta(microseconds=1)).isoformat()
    append_validated_snapshot(db,old)
    db.commit()
    assert get_latest_compatible_snapshot(db).snapshot_id==ident
    assert db.scalar(select(func.count()).select_from(Row))==2


def test_refresh_then_identifier_tie_break(db,snapshot):
    from datetime import datetime
    later=deepcopy(snapshot)
    earlier=deepcopy(snapshot)
    earlier["refreshed_at"]=(datetime.fromisoformat(later["refreshed_at"])-timedelta(seconds=1)).isoformat()
    for r in earlier["sources"].values():
        r["retrieved_at"]=earlier["refreshed_at"]
    expected=append_validated_snapshot(db,later)
    append_validated_snapshot(db,earlier)
    db.commit()
    assert get_latest_compatible_snapshot(db).snapshot_id==expected
    expected=append_validated_snapshot(db,later)
    db.commit()
    assert get_latest_compatible_snapshot(db).snapshot_id==expected


@pytest.mark.parametrize("key",["model_version","snapshot_schema_version","feature_schema_id"])
def test_incompatible_rows_are_filtered(db,snapshot,key):
    ident=append_validated_snapshot(db,snapshot)
    db.commit()
    row=db.get(Row,ident)
    values={c.name:getattr(row,c.name) for c in Row.__table__.columns if c.name!="snapshot_id"}
    values[key]="different"
    db.add(Row(**values))
    db.commit()
    assert get_latest_compatible_snapshot(db).snapshot_id==ident


@pytest.mark.parametrize("kind",["json","relational"])
def test_bad_newest_is_not_silently_replaced(db,snapshot,kind):
    append_validated_snapshot(db,snapshot)
    ident=append_validated_snapshot(db,snapshot)
    db.commit()
    row=db.get(Row,ident)
    if kind=="json":
        payload=deepcopy(row.snapshot)
        del payload["sources"]["FRED:EFFR"]
        row.snapshot=payload
    else:
        row.sample_date=row.state_cutoff_date=row.sample_date-timedelta(days=1)
    db.commit()
    with pytest.raises(SnapshotStorageError,match="Newest compatible"):
        get_latest_compatible_snapshot(db)


def test_caller_rollback_and_failed_flush_preserve_previous(db,snapshot):
    ident=append_validated_snapshot(db,snapshot)
    db.commit()
    append_validated_snapshot(db,snapshot)
    db.rollback()
    assert db.scalar(select(func.count()).select_from(Row))==1
    # Real SQLite database rejection, not a mocked success path.
    db.connection().exec_driver_sql(
        "CREATE TRIGGER reject_test_insert BEFORE INSERT ON scenario_market_state_snapshots "
        "BEGIN SELECT RAISE(ABORT, 'test persistence failure'); END")
    db.commit()
    with pytest.raises(IntegrityError):
        append_validated_snapshot(db,snapshot)
    db.rollback()
    assert get_latest_compatible_snapshot(db).snapshot_id==ident
    assert db.scalar(select(func.count()).select_from(Row))==1


def test_postgres_model_compilation_not_live_database_verification():
    ddl=str(CreateTable(Row.__table__).compile(dialect=postgresql.dialect()))
    assert "BIGINT GENERATED ALWAYS AS IDENTITY" in ddl
    assert "snapshot JSONB NOT NULL" in ddl
    assert ddl.count("TIMESTAMP WITH TIME ZONE")==2
    assert "scenario_state_metadata" in ddl
    index=next(iter(Row.__table__.indexes))
    assert "information_cutoff_at DESC, refreshed_at DESC, snapshot_id DESC" in str(
        CreateIndex(index).compile(dialect=postgresql.dialect()))


def test_migration_refuses_sqlite_before_connecting(db):
    with pytest.raises(MigrationError,match="PostgreSQL"):
        run(db.get_bind(),apply=True,confirm_database="postgres")


def test_constraint_comparison_detects_changed_expression():
    assert _canonical("CHECK ((sample_date = state_cutoff_date))")==_canonical("sample_date = state_cutoff_date")
    assert _canonical("sample_date = state_cutoff_date")!=_canonical("sample_date <= state_cutoff_date")
    assert _canonical("status = 'VALID'")!=_canonical("status = 'valid'")
    assert _canonical("status = 'V ALID'")!=_canonical("status = 'VALID'")


def test_reviewed_sql_constraints_match_model_and_include_protections():
    from sqlalchemy import CheckConstraint
    from scripts.migrate_scenario_state import SQL_PATH
    import re
    sql=SQL_PATH.read_text(encoding="utf-8")
    for constraint in Row.__table__.constraints:
        if not isinstance(constraint,CheckConstraint):
            continue
        match=re.search(r"CONSTRAINT "+constraint.name+r" CHECK \(",sql)
        assert match is not None
        start=match.end()
        end=start
        depth=1
        while depth:
            if sql[end]=="(":depth+=1
            elif sql[end]==")":depth-=1
            end+=1
        assert _canonical(sql[start:end-1])==_canonical(str(constraint.sqltext))
    assert "BEFORE UPDATE OR DELETE OR TRUNCATE" in sql
    assert "ENABLE ROW LEVEL SECURITY" in sql
    assert "CREATE POLICY" not in sql and "GRANT " not in sql


def test_apply_requires_database_confirmation_before_connection(monkeypatch):
    engine=create_engine("postgresql+psycopg2://localhost/dedicated_test")
    monkeypatch.setattr(engine,"connect",lambda:pytest.fail("must reject before connecting"))
    try:
        with pytest.raises(MigrationError,match="confirm-database"):
            run(engine,apply=True,confirm_database="wrong")
    finally:
        engine.dispose()


def test_check_is_read_only_and_never_executes_migration(monkeypatch):
    from unittest.mock import MagicMock
    from scripts import migrate_scenario_state as migration
    engine=MagicMock()
    engine.dialect.name="postgresql"
    engine.url.database="postgres"
    c=engine.connect.return_value.__enter__.return_value
    c.execute.return_value.scalar_one.side_effect=["postgres","public"]
    monkeypatch.setattr(migration,"verify_schema",lambda conn:{"checked":True})
    assert run(engine)=={"checked":True}
    commands=[x.args[0] for x in c.exec_driver_sql.call_args_list]
    assert commands[0]=="SET TRANSACTION READ ONLY"
    assert all(not any(token in sql for token in ("CREATE ","ALTER ","INSERT ","UPDATE ","DELETE ")) for sql in commands)


@pytest.mark.parametrize("schema",["auth","storage","public; DROP TABLE x","scenario_accept_shared"])
def test_migration_refuses_non_application_or_non_unique_acceptance_schema(schema):
    engine=create_engine("postgresql+psycopg2://localhost/dedicated_test")
    try:
        with pytest.raises(MigrationError,match="isolated acceptance schema"):
            run(engine,schema=schema)
    finally:
        engine.dispose()
