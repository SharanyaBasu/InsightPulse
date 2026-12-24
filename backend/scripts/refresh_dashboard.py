"""Independent dashboard refresh/check command; never migrates or makes backups."""
import argparse
import json


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--scheduled", action="store_true", help="Refresh only during 20:00-23:59 New York; check otherwise.")
    modes.add_argument("--check-only", action="store_true", help="Stored-data freshness only; no providers, Gemini or writes.")
    args = parser.parse_args(argv)
    try:
        from db import engine
        if engine.dialect.name != "postgresql":
            print(json.dumps(dict(status="FAILED", code="POSTGRES_REQUIRED")))
            return 1
        from services.dashboard_refresh import run_dashboard
        if args.check_only:
            receipt, code = run_dashboard(check_only=True)
        else:
            from refresh_service import run_scheduled_dashboard
            receipt, code = run_scheduled_dashboard(run_dashboard, scheduled=args.scheduled)
        print(json.dumps(receipt, allow_nan=False))
        if code:
            print("::error::Dashboard maintenance needs attention. Review the sanitized operation codes and stored observation dates.")
        elif receipt.get("freshness", {}).get("status") == "BEHIND":
            print("::warning::Dashboard observations have not advanced; bounded retries or the morning check will reassess.")
        elif receipt.get("freshness", {}).get("components", {}).get("market_summary", {}).get("validation", "verified") != "verified":
            print("::warning::Dashboard summary is fallback/unverified. Preserve its validation disclosure; do not repeatedly regenerate it.")
        return code
    except Exception:
        print(json.dumps(dict(status="FAILED", code="DASHBOARD_CONFIGURATION_OR_OPERATION_FAILED")))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
