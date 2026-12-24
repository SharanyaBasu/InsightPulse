"""Explicit opt-in isolated PostgreSQL acceptance. Never touches public data."""
from datetime import date
from uuid import uuid4

import pandas as pd
from sqlalchemy import create_engine, event, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import sessionmaker

from models import MacroData, MarketData, SourceObservation
from scripts.migrate_source_observations import run, verify_schema, verify_target
from services.ingestion_service import ingest_macro_data, ingest_market_data
from services.ingestion_validation import MACRO_COLUMNS, MARKET_COLUMNS
from services.dashboard_errors import DashboardDataError


def verify_isolated_postgres(engine):
    verify_target(engine)
    schema = "dashboard_accept_" + uuid4().hex
    created = False
    isolated = None
    results = {}
    try:
        with engine.begin() as connection:
            exists = connection.execute(text("SELECT EXISTS(SELECT 1 FROM pg_namespace WHERE nspname=:s)"), {"s": schema}).scalar_one()
            if exists:
                raise ValueError("Acceptance schema unexpectedly exists")
            connection.exec_driver_sql('CREATE SCHEMA "' + schema + '"')
        created = True
        first = run(engine, apply=True, confirm_database=engine.url.database, schema=schema)
        assert first == run(engine, apply=True, confirm_database=engine.url.database, schema=schema)
        assert first == run(engine, schema=schema)
        results["migration_repeat_and_model_agreement"] = True
        isolated = create_engine(engine.url, pool_pre_ping=True).execution_options(schema_translate_map={None: schema})
        @event.listens_for(isolated, "begin")
        def search_path(connection):
            connection.exec_driver_sql('SET LOCAL search_path="' + schema + '",pg_catalog')
        for model in (MacroData, MarketData):
            model.__table__.create(isolated)
        factory = sessionmaker(bind=isolated)
        macro = pd.DataFrame({key: [1.0, 2.0] for key in MACRO_COLUMNS}, index=pd.date_range("2026-01-01", periods=2))
        macro.attrs["observation_dates"] = {"CPI": "2025-12-01", "DGS10": "2026-01-02"}
        market = pd.DataFrame({key: [1.0, 2.0] for key in MARKET_COLUMNS}, index=macro.index)
        with factory() as db:
            assert ingest_macro_data(db, macro) == ingest_market_data(db, market) == 2
            assert db.get(SourceObservation, "CPI").observed_on == date(2025, 12, 1)
        results["server_read_write_and_source_dates"] = True
        import overview_service
        original = overview_service.SessionLocal
        try:
            overview_service.SessionLocal = factory
            assert overview_service.macro_observation_dates() == {"CPI": "2025-12-01", "DGS10": "2026-01-02"}
            assert len(overview_service._load_macro_df()) == 2
        finally:
            overview_service.SessionLocal = original
        results["overview_query_compatibility"] = True
        for model, candidate, function in ((MacroData, macro, ingest_macro_data), (MarketData, market, ingest_market_data)):
            def fail(mapper, connection, row):
                if row.date == date(2026, 1, 2):
                    raise RuntimeError("isolated failure")
            event.listen(model, "before_insert", fail)
            try:
                with factory() as db:
                    try:
                        function(db, candidate)
                    except DashboardDataError:
                        pass
                    else:
                        raise AssertionError("Expected insertion failure")
            finally:
                event.remove(model, "before_insert", fail)
            with factory() as db:
                assert len(db.execute(select(model)).scalars().all()) == 2
                assert db.get(SourceObservation, "CPI").observed_on == date(2025, 12, 1)
        results["failed_replacement_rolls_back_rows_and_metadata"] = True
        with engine.connect() as connection:
            verify_schema(connection, schema=schema)
            roles = connection.execute(text("SELECT rolname FROM pg_roles WHERE rolname IN ('anon','authenticated')")).scalars().all()
        for role in roles:
            with engine.connect() as browser:
                transaction = browser.begin()
                try:
                    browser.exec_driver_sql('SET LOCAL ROLE "' + role + '"')
                    browser.exec_driver_sql('SELECT * FROM "' + schema + '".source_observations')
                except DBAPIError as exc:
                    assert getattr(exc.orig, "pgcode", None) == "42501"
                else:
                    raise AssertionError("Browser access unexpectedly succeeded")
                finally:
                    transaction.rollback()
        results["browser_access_denied"] = True
        return results
    finally:
        if isolated is not None:
            isolated.dispose()
        if created:
            assert schema.startswith("dashboard_accept_") and len(schema.removeprefix("dashboard_accept_")) == 32
            with engine.begin() as connection:
                connection.exec_driver_sql('DROP SCHEMA "' + schema + '" CASCADE')
            with engine.connect() as connection:
                assert not connection.execute(text("SELECT EXISTS(SELECT 1 FROM pg_namespace WHERE nspname=:s)"), {"s": schema}).scalar_one()
            results["temporary_schema_removed"] = True
