"""Narrow, transactional migration; refuse incompatible existing tables."""
import argparse
import hashlib
from pathlib import Path
import re

from sqlalchemy import inspect, text

TABLE = "source_observations"
TARGET_FINGERPRINT = "eeb1f26533cbca3c614d6a781b784d037035ed1da0bfeb4054e294afb24d2cbb"
SQL_PATH = Path(__file__).resolve().parents[1] / "migrations/002_source_observations.sql"


class MigrationError(ValueError):
    pass


def verify_target(engine):
    url = engine.url
    digest = hashlib.sha256(f"{url.host}:{url.port}/{url.database}|{url.username}".encode()).hexdigest()
    if engine.dialect.name != "postgresql" or digest != TARGET_FINGERPRINT:
        raise MigrationError("Configured database is not the verified InsightPulse PostgreSQL target.")


def _schema(schema):
    if schema != "public" and not re.fullmatch(r"dashboard_accept_[0-9a-f]{32}", schema):
        raise MigrationError("Only public or a uniquely named acceptance schema is permitted.")
    return schema


def verify_schema(connection, *, schema="public"):
    _schema(schema)
    from models import SourceObservation
    inspector = inspect(connection)
    if not inspector.has_table(TABLE, schema=schema):
        raise MigrationError("source_observations is absent; explicit migration is required.")
    columns = inspector.get_columns(TABLE, schema=schema)
    actual = {col["name"]: (col["type"].compile(dialect=connection.dialect).upper(), col["nullable"])
              for col in columns}
    expected = {col.name: (col.type.compile(dialect=connection.dialect).upper(), col.nullable)
                for col in SourceObservation.__table__.columns}
    if actual != expected or any(col.get("default") is not None for col in columns):
        raise MigrationError("Existing source_observations columns/types/nullability differ; no alterations performed.")
    if inspector.get_pk_constraint(TABLE, schema=schema)["constrained_columns"] != ["metric"]:
        raise MigrationError("Unexpected source_observations primary key.")
    if (inspector.get_foreign_keys(TABLE, schema=schema) or inspector.get_check_constraints(TABLE, schema=schema)
            or inspector.get_unique_constraints(TABLE, schema=schema) or inspector.get_indexes(TABLE, schema=schema)):
        raise MigrationError("Unexpected source_observations constraints or indexes; review required.")
    relation = schema + "." + TABLE
    if not connection.execute(text("SELECT relrowsecurity FROM pg_class WHERE oid=to_regclass(:rel)"), {"rel": relation}).scalar_one():
        raise MigrationError("source_observations RLS is disabled.")
    if connection.execute(text("SELECT count(*) FROM pg_policies WHERE schemaname=:s AND tablename=:t"), {"s": schema, "t": TABLE}).scalar_one():
        raise MigrationError("Unexpected browser/client policies.")
    if connection.execute(text("SELECT count(*) FROM pg_trigger WHERE tgrelid=to_regclass(:rel) AND NOT tgisinternal"), {"rel": relation}).scalar_one():
        raise MigrationError("Unexpected source_observations triggers.")
    grants = connection.execute(text("""
        SELECT a.grantee FROM pg_class c CROSS JOIN LATERAL
        aclexplode(COALESCE(c.relacl,acldefault('r',c.relowner))) a
        LEFT JOIN pg_roles r ON r.oid=a.grantee
        WHERE c.oid=to_regclass(:rel) AND (a.grantee=0 OR r.rolname IN ('anon','authenticated'))
    """), {"rel": relation}).all()
    if grants:
        raise MigrationError("Unexpected PUBLIC/browser table privileges.")
    for role in connection.execute(text("SELECT rolname FROM pg_roles WHERE rolname IN ('anon','authenticated')")).scalars():
        if connection.execute(text("SELECT has_table_privilege(:r,:t,'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')"), {"r": role, "t": relation}).scalar_one():
            raise MigrationError("Browser role has inherited table privileges.")
    if not connection.execute(text("SELECT has_table_privilege(current_user,:t,'SELECT') AND has_table_privilege(current_user,:t,'INSERT') AND has_table_privilege(current_user,:t,'DELETE')"), {"t": relation}).scalar_one():
        raise MigrationError("Backend migration role lacks intended table access.")
    return dict(table=relation, columns=2, primary_key=["metric"], rls=True, browser_access=False)


def run(engine, *, apply=False, confirm_database=None, schema="public"):
    verify_target(engine)
    _schema(schema)
    if apply and confirm_database != engine.url.database:
        raise MigrationError("Application requires confirmation of the configured database name.")
    with engine.connect() as connection, connection.begin():
        if not apply:
            connection.exec_driver_sql("SET TRANSACTION READ ONLY")
        connection.exec_driver_sql("SET LOCAL statement_timeout='15000ms'")
        connection.exec_driver_sql("SET LOCAL lock_timeout='5000ms'")
        valid = connection.execute(text("SELECT current_database()=:d AND current_schema()='public'"), {"d": engine.url.database}).scalar_one()
        if not valid:
            raise MigrationError("Unexpected database or application schema.")
        if apply:
            connection.execute(text("SELECT pg_advisory_xact_lock(173412,2)"))
            if not inspect(connection).has_table(TABLE, schema=schema):
                with connection.connection.cursor() as cursor:
                    cursor.execute(SQL_PATH.read_text(encoding="utf-8").replace("public.", schema + "."))
        return verify_schema(connection, schema=schema)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--check", action="store_true")
    action.add_argument("--apply", action="store_true")
    parser.add_argument("--confirm-database")
    args = parser.parse_args(argv)
    try:
        from db import engine
        print(run(engine, apply=args.apply, confirm_database=args.confirm_database))
        return 0
    except MigrationError as exc:
        print("Migration rejected:", str(exc))
    except Exception:
        print("Migration failed; no changes committed. Check target, connectivity and permissions.")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
