"""Explicit acceptance helper; NOT automatically run by pytest.

Uses a uniquely named empty schema, never public snapshot rows. Requires an
explicitly approved PostgreSQL engine. Removes only its own schema in finally.
"""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from uuid import uuid4

from sqlalchemy import text, select, func
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from models import ScenarioMarketStateSnapshot as Row
from scripts.migrate_scenario_state import run, verify_schema
from services.scenario_state_store import append_validated_snapshot, get_latest_compatible_snapshot


def verify_isolated_postgres(engine):
    if engine.dialect.name != "postgresql":
        raise ValueError("PostgreSQL required")
    # Generate source inputs entirely offline before opening any database session.
    from scenario_modeling.tests.test_current_market_state import RefreshTests
    fixture = RefreshTests()
    fixture.setUp()
    try:
        snapshot = fixture.refresh()
    finally:
        fixture.doCleanups()
    newer_snapshot = deepcopy(snapshot)
    newer_snapshot.update(sample_date="2024-07-05",state_cutoff_date="2024-07-05",
                          information_cutoff_at="2024-07-05T20:00:00Z")
    for record in newer_snapshot["sources"].values():
        record["freshness"]["age_calendar_days"] += 2
    for calculation in newer_snapshot["sources"]["ALFRED:CPIAUCSL"]["calculations"].values():
        calculation["age_calendar_days"] += 2
    schema = "scenario_accept_" + uuid4().hex
    qualified = schema + ".scenario_market_state_snapshots"
    translated = engine.execution_options(schema_translate_map={None:schema})
    results = {}
    created = False
    try:
        with engine.begin() as c:
            if c.execute(text("SELECT EXISTS(SELECT 1 FROM pg_namespace WHERE nspname=:s)"),{"s":schema}).scalar():
                raise ValueError("Acceptance schema unexpectedly exists")
            c.exec_driver_sql('CREATE SCHEMA "'+schema+'"')
        created = True
        print("Isolated schema created:", schema, flush=True)
        results["migration"] = run(engine,apply=True,confirm_database=engine.url.database,schema=schema)
        assert run(engine,apply=True,confirm_database=engine.url.database,schema=schema)==results["migration"]
        assert run(engine,schema=schema)==results["migration"]
        results["migration_repeat_and_check"] = True
        with Session(translated) as db:
            ident = append_validated_snapshot(db,snapshot)
            db.commit()
            row = get_latest_compatible_snapshot(db)
            assert ident > 0 and row.snapshot_id == ident
            assert row.snapshot == snapshot and row.information_cutoff_at.utcoffset() is not None
            assert row.refreshed_at.utcoffset() is not None
            results["jsonb_identity_timezone"] = True
        for operation in ("UPDATE "+qualified+" SET model_version=model_version",
                          "DELETE FROM "+qualified, "TRUNCATE "+qualified):
            try:
                with engine.begin() as c:
                    c.exec_driver_sql(operation)
            except DBAPIError as e:
                assert getattr(e.orig,"pgcode",None)=="55000"
            else:
                raise AssertionError("Append-only operation unexpectedly succeeded")
        results["update_delete_truncate_rejected"] = True
        # Real database constraint rejection, bypassing application validation.
        for column,value in (("sample_date","'2000-01-01'::date"),
                             ("snapshot","'{}'::jsonb"),
                             ("refreshed_at","'2000-01-01'::timestamptz")):
            names=[x.name for x in Row.__table__.columns if x.name!="snapshot_id"]
            values=[value if n==column else n for n in names]
            sql="INSERT INTO "+qualified+" ("+",".join(names)+") SELECT "+",".join(values)+" FROM "+qualified+" LIMIT 1"
            try:
                with engine.begin() as c:c.exec_driver_sql(sql)
            except DBAPIError as e:
                assert getattr(e.orig,"pgcode",None)=="23514"
            else:
                raise AssertionError("Constraint unexpectedly accepted inconsistent JSON/metadata")
        results["constraints"] = True
        with Session(translated) as db:
            append_validated_snapshot(db,snapshot)
            db.rollback()
            assert db.scalar(select(func.count()).select_from(Row))==1
        results["rollback"] = True
        # Both transactions hold inserts concurrently; newer commits before older.
        from threading import Event
        inserted, committed = Event(), Event()
        def old_insert():
            with Session(translated) as db:
                old_id=append_validated_snapshot(db,snapshot)
                inserted.set()
                if not committed.wait(30):raise TimeoutError("Newer insert did not commit")
                db.commit()
                return old_id
        def new_insert():
            if not inserted.wait(30):raise TimeoutError("Older insert did not start")
            try:
                with Session(translated) as db:
                    new_id=append_validated_snapshot(db,newer_snapshot)
                    db.commit()
                    return new_id
            finally:committed.set()
        with ThreadPoolExecutor(max_workers=2) as pool:
            first=pool.submit(old_insert);second=pool.submit(new_insert)
            old_id,new_id=first.result(timeout=40),second.result(timeout=40)
        with Session(translated) as db:
            assert get_latest_compatible_snapshot(db).snapshot_id==new_id
            assert db.scalar(select(func.count()).select_from(Row))==3
        results["concurrent_cutoff_first"] = True
        with engine.connect() as c:
            verify_schema(c,schema=schema)  # Includes effective browser-role privileges.
            for role in c.execute(text("SELECT rolname FROM pg_roles WHERE rolname IN ('anon','authenticated')")).scalars().all():
                # No schema grants are introduced even for this test.
                with engine.connect() as browser:
                    tx=browser.begin()
                    try:
                        browser.exec_driver_sql('SET LOCAL ROLE "'+role+'"')
                        browser.exec_driver_sql("SELECT * FROM "+qualified)
                    except DBAPIError as e:
                        assert getattr(e.orig,"pgcode",None)=="42501"
                    else:raise AssertionError("Browser access unexpectedly succeeded")
                    finally:tx.rollback()
        results["browser_access_denied"] = True
        return results
    finally:
        if created:
            # Only the exact locally generated schema can be removed, never public.
            import re
            assert re.fullmatch(r"scenario_accept_[0-9a-f]{32}",schema)
            with engine.begin() as c:
                c.exec_driver_sql('DROP SCHEMA "'+schema+'" CASCADE')
            with engine.connect() as c:
                assert not c.execute(text("SELECT EXISTS(SELECT 1 FROM pg_namespace WHERE nspname=:s)"),
                                     {"s":schema}).scalar()
            print("Isolated schema removed:",schema,flush=True)
