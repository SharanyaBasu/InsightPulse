"""Explicit restoration evidence and secured backup utilities, never startup code."""
import csv
from datetime import UTC, datetime
import hashlib
from io import StringIO
import json
import os
from pathlib import Path
import re
import subprocess

from sqlalchemy import inspect, text

from scripts.migrate_source_observations import verify_target

TABLE_DATES = {
    "market_data": "date", "macro_data": "date", "equity_quotes": "timestamp",
    "crypto_quotes": "timestamp", "calculated_metrics": "timestamp",
    "ingestion_runs": "finished_at", "market_state": "date", "market_summary": "date",
    "source_observations": "observed_on", "scenario_market_state_snapshots": "information_cutoff_at",
}
RESTORED_TABLES = tuple(name for name in TABLE_DATES if name not in ("source_observations", "scenario_market_state_snapshots"))


def database_inventory(engine):
    verify_target(engine)
    result = {}
    with engine.connect() as connection, connection.begin():
        connection.exec_driver_sql("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        connection.exec_driver_sql("SET LOCAL timezone='UTC'")
        connection.exec_driver_sql("SET LOCAL statement_timeout='30000ms'")
        inspector = inspect(connection)
        if connection.execute(text("SELECT current_schema()='public'")).scalar_one() is not True:
            raise ValueError("Unexpected application schema")
        for table, field in TABLE_DATES.items():
            if not inspector.has_table(table, schema="public"):
                result[table] = dict(exists=False)
                continue
            summary = connection.execute(text(f'SELECT count(*) AS rows, min("{field}") AS earliest, max("{field}") AS latest FROM public."{table}"')).mappings().one()
            data_hash = connection.execute(text(f"SELECT md5(COALESCE(string_agg(j,'' ORDER BY j),'')) FROM (SELECT row_to_json(t)::text AS j FROM public.\"{table}\" t) x")).scalar_one()
            schema = dict(columns=inspector.get_columns(table, schema="public"),
                          primary_key=inspector.get_pk_constraint(table, schema="public"),
                          indexes=inspector.get_indexes(table, schema="public"),
                          checks=inspector.get_check_constraints(table, schema="public"))
            security = connection.execute(text("SELECT relrowsecurity,relforcerowsecurity,relacl::text FROM pg_class WHERE oid=to_regclass(:r)"), {"r": "public."+table}).mappings().one()
            schema["security"] = dict(security)
            encoded = json.dumps(schema, default=str, sort_keys=True).encode()
            result[table] = dict(exists=True, **dict(summary), data_md5=data_hash,
                                 schema_sha256=hashlib.sha256(encoded).hexdigest(), schema=schema)
    return result


def inventory_summary(inventory):
    return {name: {key:value for key,value in record.items() if key != "schema"}
            for name, record in inventory.items()}


def create_backup(engine, directory):
    """Fresh user-private directory outside Git; exact JSON rows plus hashes."""
    verify_target(engine)
    root = Path(directory).resolve()
    project = Path(__file__).resolve().parents[2]
    if not root.is_absolute() or root == project or project in root.parents or root.exists():
        raise ValueError("Backup must be new and outside the repository")
    root.mkdir(parents=True, mode=0o700)
    if os.name == "nt":
        account = subprocess.run(["whoami", "/user", "/fo", "csv", "/nh"], check=True, capture_output=True, text=True)
        sid = next(csv.reader(StringIO(account.stdout.strip())))[1]
        if not re.fullmatch(r"S-1-[0-9-]+", sid):
            raise ValueError("Could not establish backup owner")
        subprocess.run(["icacls", str(root), "/inheritance:r", "/grant:r",
                        f"*{sid}:(OI)(CI)F", "*S-1-5-18:(OI)(CI)F"],
                       check=True, capture_output=True, text=True)
    before = database_inventory(engine)
    manifest = dict(created_at=datetime.now(UTC).isoformat(), tables={}, before=before)
    with engine.connect() as connection, connection.begin():
        connection.exec_driver_sql("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        connection.exec_driver_sql("SET LOCAL timezone='UTC'")
        for table in RESTORED_TABLES:
            rows = connection.execute(text(f'SELECT row_to_json(t)::text FROM public."{table}" t ORDER BY id')).scalars().all()
            payload = ("\n".join(rows) + ("\n" if rows else "")).encode()
            path = root / (table + ".jsonl")
            path.write_bytes(payload)
            expected = hashlib.sha256(payload).hexdigest()
            if hashlib.sha256(path.read_bytes()).hexdigest() != expected:
                raise ValueError("Backup verification failed")
            if len(rows) != before[table]["rows"]:
                raise ValueError("Database changed during backup; stop and review")
            manifest["tables"][table] = dict(file=path.name, rows=len(rows), bytes=len(payload), sha256=expected)
    after = database_inventory(engine)
    if inventory_summary(before) != inventory_summary(after):
        raise ValueError("Database changed during backup; stop and review")
    (root / "manifest.json").write_text(json.dumps(manifest, default=str, sort_keys=True, indent=2), encoding="utf-8")
    return root, manifest


def check_dashboard_schema(engine):
    """Existing dashboard columns must match the application; never auto-alter."""
    verify_target(engine)
    from models import MarketData, MacroData, EquityQuote, CryptoQuote, CalculatedMetric, IngestionRun, MarketState, MarketSummary
    with engine.connect() as connection:
        inspector = inspect(connection)
        for model in (MarketData, MacroData, EquityQuote, CryptoQuote, CalculatedMetric, IngestionRun, MarketState, MarketSummary):
            columns = {column["name"]: column for column in inspector.get_columns(model.__tablename__, schema="public")}
            for expected in model.__table__.columns:
                if expected.name not in columns:
                    raise ValueError("Dashboard column missing: " + model.__tablename__ + "." + expected.name)
                actual = columns[expected.name]
                # PostgreSQL reflection normalizes SQLAlchemy Float to DOUBLE PRECISION.
                expected_type = expected.type.compile(dialect=connection.dialect).upper()
                actual_type = actual["type"].compile(dialect=connection.dialect).upper()
                if expected_type == "FLOAT": expected_type = "DOUBLE PRECISION"
                if expected_type != actual_type or actual["nullable"] != expected.nullable:
                    raise ValueError("Dashboard column mismatch: " + model.__tablename__ + "." + expected.name)
    return dict(tables=8, compatible=True)
