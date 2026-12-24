"""Explicit PostgreSQL-only migration. Run from backend: python -m scripts.migrate_scenario_state."""
import argparse
from pathlib import Path
import re

from sqlalchemy import inspect, text, CheckConstraint

TABLE = "scenario_market_state_snapshots"
FUNCTION = "reject_scenario_state_mutation"
SQL_PATH = Path(__file__).resolve().parents[1] / "migrations/001_scenario_market_state_snapshots.sql"


class MigrationError(ValueError):
    pass


def _canonical(sql):
    # pg_get_constraintdef emits :: casts and extra parentheses. Compare the
    # expressions, not their names alone; this is deliberately conservative.
    sql = re.sub(r"CAST\(([^()]+) AS (?:text|timestamptz)\)", r"\1", sql, flags=re.I)
    sql = re.sub(r"::(?:text|timestamp with time zone)", "", sql, flags=re.I)
    pieces = re.split(r"('(?:''|[^'])*')", sql)
    return "".join(part if i % 2 else re.sub(r'[\s()"]', "", part).lower()
                   for i, part in enumerate(pieces)).removeprefix("check")


def verify_schema(c, *, schema="public"):
    """Read-only catalog inspection; raises on incomplete or altered definitions."""
    from models import ScenarioMarketStateSnapshot
    if schema != "public" and not re.fullmatch(r"scenario_accept_[0-9a-f]{32}", schema):
        raise MigrationError("Only public or an isolated acceptance schema is supported.")
    relation = schema + "." + TABLE
    sequence = relation + "_snapshot_id_seq"
    inspector = inspect(c)
    if not inspector.has_table(TABLE, schema=schema):
        raise MigrationError("Snapshot table is absent; migration has not been applied.")
    expected_types = {
        "snapshot_id":"BIGINT", "model_version":"TEXT", "snapshot_schema_version":"TEXT",
        "feature_schema_id":"TEXT", "sample_date":"DATE", "state_cutoff_date":"DATE",
        "information_cutoff_at":"TIMESTAMP WITH TIME ZONE", "refreshed_at":"TIMESTAMP WITH TIME ZONE",
        "snapshot":"JSONB"}
    cols = inspector.get_columns(TABLE, schema=schema)
    if {x["name"]:x["type"].compile(dialect=c.dialect).upper() for x in cols} != expected_types or any(x["nullable"] for x in cols):
        raise MigrationError("Unexpected columns, types or nullability.")
    if not next(x for x in cols if x["name"]=="snapshot_id").get("identity",{}).get("always"):
        raise MigrationError("Expected GENERATED ALWAYS identity.")
    if inspector.get_pk_constraint(TABLE,schema=schema)["constrained_columns"] != ["snapshot_id"]:
        raise MigrationError("Unexpected primary key.")
    expected = {x.name:_canonical(str(x.sqltext)) for x in ScenarioMarketStateSnapshot.__table__.constraints
                if isinstance(x,CheckConstraint)}
    actual = {x["name"]:_canonical(x["sqltext"]) for x in inspector.get_check_constraints(TABLE,schema=schema)}
    if actual != expected:
        raise MigrationError("Snapshot check-constraint definitions differ from the model contract.")
    indexes = inspector.get_indexes(TABLE,schema=schema)
    latest = next((x for x in indexes if x["name"]=="scenario_state_latest"),None)
    names = ["model_version","snapshot_schema_version","feature_schema_id",
             "information_cutoff_at","refreshed_at","snapshot_id"]
    if (latest is None or latest["unique"] or latest["column_names"] != names
            or any("desc" not in latest.get("column_sorting",{}).get(k,()) for k in names[-3:])
            or latest.get("dialect_options",{}).get("postgresql_where")):
        raise MigrationError("Latest-snapshot index definition differs.")
    if not c.execute(text("SELECT relrowsecurity FROM pg_class WHERE oid=to_regclass(:rel)"),{"rel":relation}).scalar_one():
        raise MigrationError("Row level security is disabled.")
    if c.execute(text("SELECT count(*) FROM pg_policies WHERE schemaname=:s AND tablename=:t"),{"s":schema,"t":TABLE}).scalar_one():
        raise MigrationError("Unexpected snapshot RLS policies; review server/client access.")
    triggers = c.execute(text("""
        SELECT t.tgname,t.tgtype,t.tgenabled,p.proname,n.nspname,p.prosrc,p.prosecdef,p.proconfig,
               pg_get_function_result(p.oid) AS result, pg_get_function_arguments(p.oid) AS args
        FROM pg_trigger t JOIN pg_proc p ON p.oid=t.tgfoid JOIN pg_namespace n ON n.oid=p.pronamespace
        WHERE t.tgrelid=to_regclass(:rel) AND NOT t.tgisinternal
    """),{"rel":relation}).mappings().all()
    body = "BEGIN RAISE EXCEPTION 'Scenario market-state snapshots are append-only' USING ERRCODE = '55000'; END;"
    if (len(triggers)!=1 or triggers[0]["tgname"]!="scenario_state_append_only"
            or triggers[0]["tgtype"]!=58 or triggers[0]["tgenabled"]!="O"
            or triggers[0]["proname"]!=FUNCTION or triggers[0]["nspname"]!=schema
            or _canonical(triggers[0]["prosrc"])!=_canonical(body) or triggers[0]["prosecdef"]
            or triggers[0]["proconfig"]!=["search_path=pg_catalog"]
            or triggers[0]["result"]!="trigger" or triggers[0]["args"]):
        raise MigrationError("Append-only trigger/function definition differs.")
    # Inspect actual object ACLs, including default grants on the identity sequence.
    grants = c.execute(text("""
        SELECT a.grantee FROM pg_class c CROSS JOIN LATERAL
        aclexplode(COALESCE(c.relacl,acldefault(CASE WHEN c.relkind='S' THEN 's'::"char" ELSE 'r'::"char" END,c.relowner))) a
        LEFT JOIN pg_roles r ON r.oid=a.grantee
        WHERE c.oid IN (to_regclass(:rel), to_regclass(:seq))
          AND (a.grantee=0 OR r.rolname IN ('anon','authenticated'))
    """),{"rel":relation,"seq":sequence}).all()
    if grants:
        raise MigrationError("Unexpected PUBLIC or browser-role object privileges.")
    for role in c.execute(text("SELECT rolname FROM pg_roles WHERE rolname IN ('anon','authenticated')")).scalars():
        allowed = c.execute(text("""
            SELECT has_table_privilege(:role,:rel,
                       'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')
                OR has_sequence_privilege(:role,:seq,
                       'USAGE,SELECT,UPDATE')
        """),{"role":role,"rel":relation,"seq":sequence}).scalar_one()
        if allowed:
            raise MigrationError("Browser role has inherited snapshot privileges.")
    return {"table":relation, "columns":len(cols), "rls":True, "append_only":True}


def run(engine, *, apply=False, confirm_database=None, schema="public"):
    if engine.dialect.name != "postgresql" or not engine.url.database:
        raise MigrationError("Explicit PostgreSQL DATABASE_URL is required; SQLite is never used.")
    if apply and confirm_database != engine.url.database:
        raise MigrationError("--apply requires --confirm-database matching the configured database name.")
    if schema != "public" and not re.fullmatch(r"scenario_accept_[0-9a-f]{32}", schema):
        raise MigrationError("Only public or an isolated acceptance schema is supported.")
    with engine.connect() as c, c.begin():
        if not apply:
            c.exec_driver_sql("SET TRANSACTION READ ONLY")
        c.exec_driver_sql("SET LOCAL statement_timeout='15000ms'")
        c.exec_driver_sql("SET LOCAL lock_timeout='5000ms'")
        if c.execute(text("SELECT current_database()")).scalar_one()!=engine.url.database:
            raise MigrationError("Connected database does not match DATABASE_URL.")
        if c.execute(text("SELECT current_schema()")).scalar_one()!="public":
            raise MigrationError("Expected public application schema.")
        if apply:
            c.execute(text("SELECT pg_advisory_xact_lock(173412, 1)"))
            if not inspect(c).has_table(TABLE,schema=schema):
                # Driver cursor executes the reviewed SQL verbatim (including
                # PL/pgSQL blocks), within this SQLAlchemy transaction.
                with c.connection.cursor() as cursor:
                    cursor.execute(SQL_PATH.read_text(encoding="utf-8").replace("public.",schema+"."))
        return verify_schema(c) if schema=="public" else verify_schema(c,schema=schema)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    actions=parser.add_mutually_exclusive_group(required=True)
    actions.add_argument("--check",action="store_true")
    actions.add_argument("--apply",action="store_true")
    parser.add_argument("--confirm-database",help="Required by --apply; must equal DATABASE_URL's database name.")
    args=parser.parse_args()
    engine = None
    try:
        from db import engine
        print(run(engine,apply=args.apply,confirm_database=args.confirm_database))
    except MigrationError as e:
        print("Migration rejected:",str(e))
        return 1
    except Exception:
        # Provider/database errors may contain credentials or complete URLs.
        print("Migration failed. No changes committed; check connectivity, privileges and schema compatibility.")
        return 1
    finally:
        if engine is not None:
            engine.dispose()
    return 0


if __name__=="__main__":
    raise SystemExit(main())
