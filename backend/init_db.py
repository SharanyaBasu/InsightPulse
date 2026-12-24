from db import Base, engine
from models import ScenarioMarketStateSnapshot, SourceObservation, RefreshJob, RefreshLock


def initialize_database(bind=None):
    """Create legacy tables only; snapshot protections require their migration."""
    target = engine if bind is None else bind
    excluded = {ScenarioMarketStateSnapshot.__table__}
    if target.dialect.name == "postgresql":
        excluded.update({SourceObservation.__table__, RefreshLock.__table__, RefreshJob.__table__})
    tables = [
        table for table in Base.metadata.sorted_tables
        if table not in excluded
    ]
    Base.metadata.create_all(bind=target, tables=tables)


if __name__ == "__main__":
    print("Creating legacy database tables...")
    initialize_database()
    print("Done. PostgreSQL protected tables require their explicit migration runners.")
