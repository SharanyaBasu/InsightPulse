"""Loopback-only integration fixture. Uses a temporary copy of the checked-in dashboard."""
import os
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory


def main():
    """Exercise the real application against an isolated, explicitly dated snapshot."""
    import uvicorn

    with TemporaryDirectory() as directory:
        db_path = Path(directory) / "preview.db"
        db_path.write_bytes(subprocess.check_output(["git", "show", "HEAD:backend/insightpulse.db"]))
        os.environ.update(DATABASE_URL=f"sqlite:///{db_path}", PYTHON_DOTENV_DISABLED="1",
                          REFRESH_SCHEDULER="0", ADMIN_TOKEN="")
        from db import engine, SessionLocal
        from init_db import initialize_database
        from models import ScenarioMarketStateSnapshot
        from scenario_modeling.tests.test_current_market_state import RefreshTests
        from services.scenario_state_store import append_validated_snapshot
        import ridge_scenario_engine
        from web import app, DIST
        from fastapi.responses import HTMLResponse

        initialize_database()
        ScenarioMarketStateSnapshot.__table__.create(engine)
        fixture = RefreshTests()
        fixture.setUp()
        try:
            snapshot = fixture.refresh()
        finally:
            fixture.doCleanups()
        instant = datetime(2024, 7, 4, 16, tzinfo=UTC)
        snapshot["refreshed_at"] = instant.isoformat()
        for record in snapshot["sources"].values():
            record["retrieved_at"] = snapshot["refreshed_at"]
        with SessionLocal.begin() as db:
            append_validated_snapshot(db, snapshot)

        class Clock(datetime):
            @classmethod
            def now(cls, tz=None):
                return instant

        ridge_scenario_engine.datetime = Clock

        @app.middleware("http")
        async def demo_label(request, call_next):
            from web import ROUTES
            if request.url.path in ROUTES:
                banner = '<div style="position:fixed;bottom:0;left:0;right:0;background:#644710;color:white;text-align:center;z-index:9999;font:14px/25px monospace">OFFLINE DEMO · Archived dashboard · Scenario fixture dated July 3, 2024</div>'
                return HTMLResponse((DIST / "index.html").read_text().replace("</body>", banner + "</body>"))
            return await call_next(request)

        uvicorn.run(app, host="127.0.0.1", port=8139, access_log=False)


if __name__ == "__main__":
    main()
