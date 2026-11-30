"""Scheduler-safe independent refresh; never invokes dashboard ingestion."""
import argparse
import json

def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    modes=parser.add_mutually_exclusive_group()
    modes.add_argument("--scheduled",action="store_true",help="Bounded 20:00-06:00 ET refresh window, including delayed jobs.")
    modes.add_argument("--check-only",action="store_true",help="Read-only cutoff freshness check; no provider calls or writes.")
    args=parser.parse_args(argv)
    try:
        from db import engine
        from services.scenario_refresh_operations import run_operation
    except Exception:
        # Engine creation can fail before any connection (e.g. malformed URL).
        # Never emit its exception text or traceback to a scheduler log.
        print(json.dumps(dict(status="FAILED",code="CONFIGURATION_OR_SCHEDULE_FAILED")))
        return 1
    if engine.dialect.name != "postgresql":
        print(json.dumps(dict(status="FAILED",code="POSTGRES_REQUIRED")))
        return 1
    try:
        receipt, code=run_operation(scheduled=args.scheduled,check_only=args.check_only)
        print(json.dumps(receipt,allow_nan=False))
        if code:
            # Fixed annotations only: never interpolate database/provider errors.
            print("::error::Scenario refresh needs attention. Inspect the sanitized JSON receipt; check credentials, provider availability and stored cutoff.")
        elif receipt.get("status") == "UNCHANGED_CUTOFF" or receipt.get("freshness", {}).get("health") == "BEHIND":
            print("::warning::Stored state remains valid but its cutoff is behind the expected session. Review the receipt and next retry; insertion time does not reset age.")
        return code
    except Exception:
        print(json.dumps(dict(status="FAILED",code="CONFIGURATION_OR_SCHEDULE_FAILED")))
    return 1


if __name__=="__main__":
    raise SystemExit(main())
