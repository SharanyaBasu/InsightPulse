"""Offline scheduling/progress checks against isolated validated SQLite state."""
from copy import deepcopy
from datetime import datetime
import json
import os
from pathlib import Path
import shutil
import subprocess
from unittest.mock import Mock

import pytest
from sqlalchemy import func, select
import yaml

from models import ScenarioMarketStateSnapshot as Row
from services import scenario_refresh_operations as ops
from services import scenario_state_service as service
from services.scenario_state_store import append_validated_snapshot


def at(text):
    return datetime.fromisoformat(text)


@pytest.fixture
def operational_state(scenario_state):
    snapshot, _, factory = scenario_state
    snapshot = deepcopy(snapshot)
    snapshot["refreshed_at"] = "2024-07-03T18:00:00+00:00"
    for source in snapshot["sources"].values():
        source["retrieved_at"] = snapshot["refreshed_at"]
    with factory.begin() as db:
        db.query(Row).delete()
        append_validated_snapshot(db, snapshot)
    return snapshot, factory


@pytest.mark.parametrize("instant,close", [
    ("2026-07-07T00:17:00Z", "2026-07-06T20:00:00Z"),  # summer 20:17
    ("2026-11-28T01:17:00Z", "2026-11-27T18:00:00Z"),  # winter early close
    ("2024-07-03T20:17:00-04:00", "2024-07-03T17:00:00Z"),
    ("2026-11-28T05:59:59-05:00", "2026-11-27T18:00:00Z"),  # delayed Saturday
    ("2026-03-10T00:17:00Z", "2026-03-09T20:00:00Z"),  # after DST change
    ("2026-11-03T01:17:00Z", "2026-11-02T21:00:00Z"),
])
def test_schedule_includes_dst_early_closes_and_delayed_runs(instant, close):
    cutoff, reason = ops.scheduled_session(at(instant))
    assert reason is None and cutoff == at(close)


@pytest.mark.parametrize("instant,reason", [
    ("2026-11-27T19:17:00-05:00", "OUTSIDE_ET_REFRESH_WINDOW"),
    ("2026-11-28T06:00:00-05:00", "OUTSIDE_ET_REFRESH_WINDOW"),
    ("2026-11-26T20:17:00-05:00", "NON_TRADING_DAY"),
    ("2026-11-29T21:17:00-05:00", "NON_TRADING_DAY"),
])
def test_schedule_is_bounded_and_skips_holidays_and_weekends(instant, reason):
    assert ops.scheduled_session(at(instant)) == (None, reason)


def test_already_current_and_legitimate_holiday_skip_without_providers(operational_state, monkeypatch):
    _, factory = operational_state
    provider = Mock(side_effect=AssertionError("must not refresh"))
    monkeypatch.setattr(service, "refresh_and_store", provider)
    for instant, status in [("2024-07-03T20:17:00-04:00", "ALREADY_CURRENT"),
                            ("2024-07-04T20:17:00-04:00", "SKIPPED")]:
        result, code = ops.run_operation(now=at(instant), scheduled=True, session_factory=factory)
        assert code == 0 and result["status"] == status
        assert result["freshness"]["missed_refresh_opportunities"] == 0
    provider.assert_not_called()


def test_real_validated_append_advances_and_then_skips(operational_state, monkeypatch):
    snapshot, factory = operational_state
    with factory.begin() as db:
        db.query(Row).delete()
    provider = Mock(return_value=snapshot)
    monkeypatch.setattr(service, "refresh_market_state", provider)
    kwargs = dict(now=at("2024-07-03T20:17:00-04:00"), scheduled=True, session_factory=factory)
    result, code = ops.run_operation(**kwargs)
    assert code == 0 and result["status"] == "ADVANCED"
    assert result["previous_information_cutoff_at"] is None
    assert result["freshness"]["serving_available"]
    assert ops.run_operation(**kwargs)[0]["status"] == "ALREADY_CURRENT"
    provider.assert_called_once_with()


def test_valid_unchanged_fallback_is_observable_not_invalid(operational_state, monkeypatch):
    snapshot, factory = operational_state
    monkeypatch.setattr(service, "refresh_market_state", Mock(return_value=snapshot))
    for count in (2, 3):
        result, code = ops.run_operation(now=at("2024-07-05T20:17:00-04:00"), scheduled=True, session_factory=factory)
        assert code == 0 and result["status"] == "UNCHANGED_CUTOFF"
        health = result["freshness"]
        assert health["health"] == "BEHIND" and health["serving_available"]
        assert health["snapshots_at_cutoff"] == count
        assert health["completed_session_lag"] == health["missed_refresh_opportunities"] == 1


@pytest.mark.parametrize("instant,health,lag,missed,code", [
    ("2024-07-05T20:17:00-04:00", "BEHIND", 1, 1, 0),
    ("2024-07-06T06:00:00-04:00", "BEHIND", 1, 1, 2),
    ("2024-07-08T20:17:00-04:00", "BEHIND", 2, 2, 2),
    ("2024-07-09T20:17:00-04:00", "STALE", 3, 3, 2),
    ("2024-07-11T20:17:00-04:00", "STALE", 5, 5, 2),
])
def test_cutoff_not_insertion_time_drives_freshness(operational_state, monkeypatch, instant, health, lag, missed, code):
    _, factory = operational_state
    forbidden = Mock(side_effect=AssertionError("check-only is read-only"))
    monkeypatch.setattr(service, "refresh_and_store", forbidden)
    result, actual_code = ops.run_operation(now=at(instant), check_only=True, session_factory=factory)
    assert actual_code == code and result["status"] == "FRESHNESS_CHECK"
    assert result["freshness"]["health"] == health
    assert result["freshness"]["completed_session_lag"] == lag
    assert result["freshness"]["missed_refresh_opportunities"] == missed
    forbidden.assert_not_called()
    with factory() as db:
        assert db.scalar(select(func.count()).select_from(Row)) == 1


def test_failure_then_recovery_and_expired_state_recovery(operational_state, monkeypatch):
    snapshot, factory = operational_state
    with factory.begin() as db:
        db.query(Row).delete()
    provider = Mock(side_effect=RuntimeError("secret-never-echo"))
    monkeypatch.setattr(service, "refresh_market_state", provider)
    kwargs = dict(now=at("2024-07-03T20:17:00-04:00"), scheduled=True, session_factory=factory)
    result, code = ops.run_operation(**kwargs)
    assert code == 1 and result["code"] == "PROVIDER_OR_CONSTRUCTION_FAILED"
    assert "secret-never-echo" not in json.dumps(result)
    provider.side_effect = None
    provider.return_value = snapshot
    assert ops.run_operation(**kwargs)[0]["status"] == "ADVANCED"
    # Expiry does not prevent an attempt. A still-old result is retained as a
    # valid snapshot but does not repair freshness or reset its cutoff age.
    result, code = ops.run_operation(now=at("2024-07-09T20:17:00-04:00"), session_factory=factory)
    assert code == 2 and result["status"] == "UNCHANGED_CUTOFF"
    assert result["freshness"]["health"] == "STALE"


def test_late_job_after_deadline_checks_and_alerts_without_refresh(operational_state, monkeypatch):
    _, factory = operational_state
    refresh = Mock(side_effect=AssertionError("out of bounded window"))
    monkeypatch.setattr(service, "refresh_and_store", refresh)
    result, code = ops.run_operation(now=at("2024-07-06T07:43:00-04:00"), scheduled=True, session_factory=factory)
    assert code == 2 and result["status"] == "SKIPPED"
    assert result["reason"] == "OUTSIDE_ET_REFRESH_WINDOW"
    assert result["freshness"]["serving_available"]  # Alert before API expiry.
    assert result["freshness"]["missed_refresh_opportunities"] == 1
    refresh.assert_not_called()


def test_missing_invalid_and_unavailable_state(operational_state, monkeypatch):
    _, factory = operational_state
    now = at("2024-07-05T20:17:00-04:00")
    with factory.begin() as db:
        row = db.execute(select(Row)).scalar_one()
        bad = deepcopy(row.snapshot)
        bad["sources"] = {}
        row.snapshot = bad
    result, code = ops.run_operation(now=now, check_only=True, session_factory=factory)
    assert code == 1 and result["freshness"]["health"] == "UNAVAILABLE"
    with factory.begin() as db:
        db.query(Row).delete()
    result, code = ops.run_operation(now=now, check_only=True, session_factory=factory)
    assert code == 2 and result["freshness"]["health"] == "MISSING"
    bad_factory = Mock(side_effect=RuntimeError("private database URL"))
    provider = Mock(side_effect=AssertionError("DB errors must not trigger providers"))
    monkeypatch.setattr(service, "refresh_and_store", provider)
    result, code = ops.run_operation(now=now, session_factory=bad_factory)
    assert code == 1 and result["freshness"]["health"] == "UNAVAILABLE"
    assert "private" not in json.dumps(result)
    provider.assert_not_called()


def test_expired_state_can_recover_to_an_advanced_cutoff(monkeypatch):
    before = dict(health="STALE", attention_required=True,
                  information_cutoff_at="2024-07-03T17:00:00Z")
    after = dict(health="CURRENT", attention_required=False,
                 information_cutoff_at="2024-07-09T20:00:00Z")
    health = Mock(side_effect=[before, after])
    monkeypatch.setattr(ops, "inspect_freshness", health)
    refresh = Mock(return_value={"snapshot_id": 2})
    monkeypatch.setattr(service, "refresh_and_store", refresh)
    result, code = ops.run_operation(now=at("2024-07-09T20:17:00-04:00"), scheduled=True)
    assert code == 0 and result["status"] == "ADVANCED"
    assert result["previous_information_cutoff_at"] == before["information_cutoff_at"]
    refresh.assert_called_once()


def test_monitor_respects_stricter_policy_and_never_weakens_limits(operational_state, monkeypatch):
    _, factory = operational_state
    now = at("2024-07-08T20:17:00-04:00")
    monkeypatch.setenv("SCENARIO_STATE_MAX_SESSION_LAG", "1")
    assert ops.inspect_freshness(now=now, session_factory=factory)["health"] == "STALE"
    monkeypatch.setenv("SCENARIO_STATE_MAX_SESSION_LAG", "10")
    monkeypatch.setenv("SCENARIO_STATE_MAX_AGE_DAYS", "30")
    health = ops.inspect_freshness(now=at("2024-07-09T20:17:00-04:00"), session_factory=factory)
    assert health["health"] == "STALE" and health["max_session_lag"] == 2 and health["max_age_days"] == 7


def test_operational_clock_is_rechecked_after_retrieval(monkeypatch):
    from datetime import timedelta
    start = at("2024-07-05T20:17:00-04:00")
    times = iter((start, start + timedelta(seconds=30)))
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return next(times)
    monkeypatch.setattr(ops, "datetime", Clock)
    health = Mock(side_effect=[
        dict(health="MISSING", attention_required=True, information_cutoff_at=None),
        dict(health="CURRENT", attention_required=False, information_cutoff_at="2024-07-05T20:00:00Z"),
    ])
    monkeypatch.setattr(ops, "inspect_freshness", health)
    monkeypatch.setattr(service, "refresh_and_store", Mock(return_value={"snapshot_id": 1}))
    assert ops.run_operation()[1] == 0
    assert health.call_args_list[1].kwargs["now"] > health.call_args_list[0].kwargs["now"]


@pytest.mark.parametrize("stage", ["VALIDATION_FAILED", "PERSISTENCE_FAILED"])
def test_refresh_errors_have_fixed_sanitized_codes(operational_state, monkeypatch, stage):
    _, factory = operational_state
    monkeypatch.setattr(service, "refresh_and_store", Mock(side_effect=service.StateRefreshOperationError(
        stage, sources=("credential-secret",), provider_code="private-url")))
    result, code = ops.run_operation(now=at("2024-07-05T20:17:00-04:00"), session_factory=factory)
    assert code == 1 and result["code"] == stage
    assert "credential-secret" not in json.dumps(result) and "private-url" not in json.dumps(result)


@pytest.mark.parametrize("code", [0, 1, 2])
def test_cli_exit_codes_and_fixed_workflow_annotations(monkeypatch, capsys, code):
    import db
    from scripts import refresh_scenario_state as cli
    engine = Mock()
    engine.dialect.name = "postgresql"
    monkeypatch.setattr(db, "engine", engine)
    runner = Mock(return_value=({"status": "FRESHNESS_CHECK"}, code))
    monkeypatch.setattr(ops, "run_operation", runner)
    assert cli.main(["--check-only"]) == code
    output = capsys.readouterr().out
    assert json.loads(output.splitlines()[0]) == {"status": "FRESHNESS_CHECK"}
    assert ("::error::" in output) == (code != 0)
    runner.assert_called_once_with(scheduled=False, check_only=True)


def test_cli_warning_and_unexpected_exception_are_sanitized(monkeypatch, capsys):
    import db
    from scripts import refresh_scenario_state as cli
    engine = Mock()
    engine.dialect.name = "postgresql"
    monkeypatch.setattr(db, "engine", engine)
    runner = Mock(return_value=({"status": "UNCHANGED_CUTOFF"}, 0))
    monkeypatch.setattr(ops, "run_operation", runner)
    assert cli.main([]) == 0
    assert "::warning::" in capsys.readouterr().out
    runner.side_effect = RuntimeError("credential-secret private-url")
    assert cli.main([]) == 1
    output = capsys.readouterr()
    assert not output.err and "credential-secret" not in output.out and "private-url" not in output.out
    assert json.loads(output.out)["code"] == "CONFIGURATION_OR_SCHEDULE_FAILED"


@pytest.mark.parametrize("event,schedule,mode,database,fred,expected,code", [
    ("schedule", "17 0,1,2,3 * * 2-6", "", "synthetic", "synthetic", " --scheduled", 0),
    ("schedule", "43 12 * * *", "", "synthetic", "", " --check-only", 0),
    ("workflow_dispatch", "", "check", "synthetic", "", " --check-only", 0),
    ("workflow_dispatch", "", "refresh", "synthetic", "synthetic", "refresh_scenario_state", 0),
    ("workflow_dispatch", "", "refresh", "synthetic", "", "Set FRED_API_KEY", 1),
    ("schedule", "43 12 * * *", "", "", "", "Set SCENARIO_DATABASE_URL", 1),
])
def test_workflow_shell_syntax_and_mode_routing(event, schedule, mode, database, fred, expected, code):
    bash = shutil.which("bash")
    if not bash and Path("C:/Program Files/Git/bin/bash.exe").is_file():
        bash = "C:/Program Files/Git/bin/bash.exe"
    if not bash:
        pytest.skip("Bash unavailable for workflow shell verification")
    root = Path(__file__).resolve().parents[2]
    document = yaml.load((root / ".github/workflows/scenario-state-refresh.yml").read_text(encoding="utf-8"), Loader=yaml.BaseLoader)
    script = document["jobs"]["refresh"]["steps"][-1]["run"]
    syntax = subprocess.run([bash, "--noprofile", "--norc", "-n"], input=script, capture_output=True, text=True, timeout=15)
    assert syntax.returncode == 0, syntax.stderr
    # Stub only the Python command: execute the actual workflow shell branches
    # without importing the app, retrieving providers or opening a database.
    script = "python() { printf 'CALL:%s\\n' \"$*\"; }\n" + script
    env = dict(os.environ, EVENT_NAME=event, EVENT_SCHEDULE=schedule, MANUAL_MODE=mode,
               DATABASE_URL=database, FRED_API_KEY=fred)
    result = subprocess.run([bash, "--noprofile", "--norc", "-e"], input=script,
                            env=env, capture_output=True, text=True, timeout=15)
    assert result.returncode == code, result.stderr
    assert expected in result.stdout
    if code:
        assert "CALL:" not in result.stdout
    elif mode == "refresh":
        assert "--scheduled" not in result.stdout and "--check-only" not in result.stdout


def test_workflow_structure_dependencies_and_secret_mapping():
    root = Path(__file__).resolve().parents[2]
    workflow = yaml.load((root / ".github/workflows/scenario-state-refresh.yml").read_text(encoding="utf-8"), Loader=yaml.BaseLoader)
    triggers = workflow["on"]
    assert [item["cron"] for item in triggers["schedule"]] == ["17 0,1,2,3 * * 2-6", "43 12 * * *"]
    assert workflow["permissions"] == {"contents": "read"}
    assert workflow["concurrency"] == {"group": "scenario-state-refresh", "cancel-in-progress": "false"}
    job = workflow["jobs"]["refresh"]
    assert "github.event.repository.default_branch" in job["if"]
    assert "vars.SCENARIO_REFRESH_ENABLED == 'true'" in job["if"]
    assert job["timeout-minutes"] == "12"
    assert job["env"]["PYTHON_DOTENV_DISABLED"] == "1"
    steps = job["steps"]
    assert steps[1]["with"]["python-version"] == "3.13"
    assert '".[refresh]"' in steps[2]["run"] and "psycopg2-binary==2.9.11" in steps[2]["run"]
    step = steps[-1]
    assert step["working-directory"] == "backend"
    assert step["env"]["DATABASE_URL"] == "${{ secrets.SCENARIO_DATABASE_URL }}"
    assert step["env"]["FRED_API_KEY"] == "${{ secrets.FRED_API_KEY }}"
    assert "--check-only" in step["run"] and "--scheduled" in step["run"]
    assert all("secrets." not in json.dumps(other) for other in steps[:-1])
