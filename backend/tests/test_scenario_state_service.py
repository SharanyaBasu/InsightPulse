"""Offline refresh/serving integration; no live database or providers."""
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from unittest.mock import Mock, patch
import json

import pytest
from sqlalchemy import select,func
from fastapi import HTTPException

from models import ScenarioMarketStateSnapshot as Row
from services import scenario_state_service as svc
from services.scenario_state_store import append_validated_snapshot
from ridge_scenario_engine import RidgeScenarioEngine, map_api_inputs_to_model_shocks
from schemas.scenario import ScenarioRunRequest, ScenarioRunResponse

NOW=datetime(2024,7,4,16,tzinfo=UTC)


def test_refresh_commits_after_provider_finishes(scenario_state,monkeypatch):
    snapshot,ident,factory=scenario_state
    provider=Mock(return_value=snapshot)
    monkeypatch.setattr(svc,"refresh_market_state",provider)
    receipt=svc.refresh_and_store(session_factory=factory)
    assert receipt["status"]=="COMMITTED" and receipt["snapshot_id"]>ident
    assert receipt["source_count"]==14 and receipt["state_feature_count"]==45
    assert len(receipt["snapshot_sha256"])==64
    with factory() as db:
        assert db.scalar(select(func.count()).select_from(Row))==2
    provider.assert_called_once_with()


@pytest.mark.parametrize("stage",["provider","validation","persist"])
def test_refresh_failures_are_sanitized_and_preserve_previous(scenario_state,monkeypatch,stage):
    snapshot,ident,factory=scenario_state
    payload=deepcopy(snapshot)
    if stage=="validation":payload["state_features"].clear()
    monkeypatch.setattr(svc,"refresh_market_state",Mock(
        side_effect=RuntimeError("credential-secret") if stage=="provider" else None,return_value=payload))
    if stage=="persist":
        def fail(db,s):
            append_validated_snapshot(db,s)
            raise RuntimeError("credential-secret")
        monkeypatch.setattr(svc,"append_validated_snapshot",fail)
    with pytest.raises(svc.StateRefreshOperationError) as error:
        svc.refresh_and_store(session_factory=factory)
    assert "credential-secret" not in str(error.value)
    with factory() as db:
        assert db.scalar(select(func.count()).select_from(Row))==1


def test_provider_before_opening_database(monkeypatch):
    events=[]
    monkeypatch.setattr(svc,"refresh_market_state",lambda:events.append("provider") or (_ for _ in ()).throw(ValueError()))
    factory=Mock()
    with pytest.raises(svc.StateRefreshOperationError):svc.refresh_and_store(session_factory=factory)
    assert events==["provider"]
    factory.begin.assert_not_called()


def state_date(day,close="20:00:00"):
    return {"information_cutoff_at":day+"T"+close+"Z"}


@pytest.mark.parametrize("cutoff,now,lag",[
    ("2024-07-03T17:00:00Z","2024-07-04T16:00:00Z",0),
    ("2024-07-03T17:00:00Z","2024-07-07T21:00:00Z",1),
    ("2026-11-25T21:00:00Z","2026-11-27T17:59:00Z",0),
    ("2026-11-25T21:00:00Z","2026-11-27T18:00:00Z",1),
    ("2024-07-03T17:00:00Z","2024-07-08T20:00:00Z",2),
])
def test_calendar_policy_counts_completed_sessions_only(cutoff,now,lag):
    result=svc.serving_age({"information_cutoff_at":cutoff},now=datetime.fromisoformat(now))
    assert result["completed_session_lag"]==lag


@pytest.mark.parametrize("snapshot,now,code",[
    (state_date("2024-07-03","17:00:00"),"2024-07-09T20:00:00Z","EXPIRED_SESSION_AGE"),
    (state_date("2024-07-03","17:00:00"),"2024-07-10T17:00:01Z","EXPIRED_CALENDAR_AGE"),
    (state_date("2024-07-05"),"2024-07-04T16:00:00Z","FUTURE_CUTOFF"),
    (state_date("2024-07-04"),"2024-07-05T21:00:00Z","AGE_UNVERIFIABLE"),
])
def test_age_rejection(snapshot,now,code):
    with pytest.raises(svc.StateUnavailableError,match=code):
        svc.serving_age(snapshot,now=datetime.fromisoformat(now))


def test_calendar_failure_and_bad_configuration_fail_closed(monkeypatch):
    monkeypatch.setattr(svc,"_calendar",Mock(side_effect=ValueError()))
    with pytest.raises(svc.StateUnavailableError,match="AGE_UNVERIFIABLE"):
        svc.serving_age(state_date("2024-07-03","17:00:00"),now=NOW)
    monkeypatch.setenv("SCENARIO_STATE_MAX_AGE_DAYS","unbounded")
    with pytest.raises(svc.StateUnavailableError):svc.serving_age(state_date("2024-07-03"),now=NOW)


def test_serving_missing_incompatible_and_invalid_newest(scenario_state):
    snapshot,ident,factory=scenario_state
    with factory.begin() as db:
        db.get(Row,ident).model_version="other"
    with pytest.raises(svc.StateUnavailableError,match="NO_COMPATIBLE"):svc.get_serving_state(now=NOW)
    with factory.begin() as db:
        db.get(Row,ident).model_version=snapshot["model_version"]
        other=append_validated_snapshot(db,snapshot)
    with factory.begin() as db:
        bad=deepcopy(snapshot);bad["sources"].clear()
        db.get(Row,other).snapshot=bad
    with pytest.raises(svc.StateUnavailableError,match="STORAGE_OR_VALIDATION"):svc.get_serving_state(now=NOW)
    with factory.begin() as db:db.query(Row).delete()
    with pytest.raises(svc.StateUnavailableError,match="NO_COMPATIBLE"):svc.get_serving_state(now=NOW)


def test_approved_source_warning_and_out_of_order_cutoff(scenario_state):
    snapshot,ident,factory=scenario_state
    # Use the existing offline provider fixture for the genuine approved CPI exception.
    from scenario_modeling.tests.test_current_market_state import RefreshTests
    fixture=RefreshTests();fixture.setUp()
    try:
        with patch("requests.get",side_effect=fixture.cpi_provider):special=fixture.refresh()
    finally:fixture.doCleanups()
    special["refreshed_at"]=snapshot["refreshed_at"]
    for record in special["sources"].values():record["retrieved_at"]=special["refreshed_at"]
    with factory.begin() as db:new_id=append_validated_snapshot(db,special)
    s,m=svc.get_serving_state(now=NOW)
    assert m["snapshot_id"]==new_id
    assert any(x["code"]=="CPI_YOY_ONE_RELEASE_EARLIER" for x in m["warnings"])
    assert s==special


def test_real_adapter_uses_stored_state_and_preserves_evidence(scenario_state,monkeypatch):
    snapshot,ident,factory=scenario_state
    monkeypatch.setattr(svc,"refresh_market_state",Mock(side_effect=AssertionError("no providers")))
    engine=RidgeScenarioEngine()
    zero=engine.predict({})
    payload={"oil_change_pct":1.,"dxy_change_pct":.25,"vix_change_points":1.}
    result=engine.predict(payload)
    runtime=__import__("ridge_scenario_engine")._load_runtime(engine.bundle_path)
    direct=runtime.predict(map_api_inputs_to_model_shocks(payload),current_state=snapshot["state_features"],
                           state_sample_date=snapshot["sample_date"],state_cutoff_date=snapshot["state_cutoff_date"],
                           diagnostic_as_of_date=NOW.date())
    assert result["state"]["snapshot_id"]==ident
    assert result["context"]["baseline_date"]==snapshot["sample_date"]
    assert len(result["projections"])==12
    for name,projection in result["projections"].items():
        assert zero["projections"][name]["incremental_scenario_effect"]==0
        for key in ("baseline_prediction","scenario_prediction","incremental_scenario_effect","unit"):
            assert projection[key]==direct["targets"][name][key]
        assert projection["confidence"]==direct["confidence"]["targets"][name]
        assert projection["warnings"]["model"]==direct["confidence"]["targets"][name]["warnings"]
    assert "bundle_directory" not in json.dumps(result)
    assert ScenarioRunResponse(**result).model_dump()["projections"]==result["projections"]
    svc.refresh_market_state.assert_not_called()


def test_unavailable_state_never_calls_runtime_predict(monkeypatch):
    runtime=Mock()
    monkeypatch.setattr("ridge_scenario_engine._load_runtime",lambda p:runtime)
    engine=RidgeScenarioEngine(state_loader=Mock(side_effect=svc.StateUnavailableError("NO_COMPATIBLE_SNAPSHOT")))
    with pytest.raises(svc.StateUnavailableError):engine.predict({})
    runtime.predict.assert_not_called()


def test_endpoint_maps_state_failure_without_detail_leaks(monkeypatch):
    import app
    monkeypatch.setattr(app,"run_scenario_engine",Mock(side_effect=svc.StateUnavailableError("NO_COMPATIBLE_SNAPSHOT")))
    with pytest.raises(HTTPException) as error:app.run_scenario(ScenarioRunRequest())
    assert error.value.status_code==503 and isinstance(error.value.detail,str)


def test_database_failure_is_sanitized_and_distinct_from_bundle_failure(monkeypatch):
    import app
    monkeypatch.setattr(svc, "SessionLocal", Mock(side_effect=RuntimeError("private connection details")))
    with pytest.raises(HTTPException) as error:
        app.run_scenario(ScenarioRunRequest())
    assert error.value.status_code == 503
    assert "STORAGE_OR_VALIDATION_FAILED" in error.value.detail
    assert "private connection details" not in error.value.detail


def test_loader_exception_is_sanitized_as_bundle_503(monkeypatch, tmp_path, caplog):
    import app
    engine = RidgeScenarioEngine(tmp_path, state_loader=Mock(side_effect=AssertionError("do not load state")))
    monkeypatch.setattr("ridge_scenario_engine.load_scenario_model_bundle",
                        Mock(side_effect=OSError("private bundle path")))
    monkeypatch.setattr(app, "run_scenario_engine", engine.predict)
    with pytest.raises(HTTPException) as error:
        app.run_scenario(ScenarioRunRequest())
    assert error.value.status_code == 503 and "model bundle" in error.value.detail
    assert "private bundle path" not in error.value.detail + caplog.text
    assert error.value.__cause__ is None
    engine.state_loader.assert_not_called()


def test_endpoint_serializes_complete_stored_state_response(scenario_state):
    import app
    result=app.run_scenario(ScenarioRunRequest(oil_change_pct=1,dxy_change_pct=.25,vix_change_points=1))
    wire=json.loads(result.model_dump_json())
    assert len(wire["projections"])==12
    assert wire["state"]["snapshot_id"]==scenario_state[1]
    assert wire["context"]["baseline_date"]==scenario_state[0]["sample_date"]
    assert set(wire)>= {"summary","regime","confidence","asset_deltas","sector_impacts","explanation"}


def test_cli_rejects_sqlite_and_sanitizes_failure(monkeypatch,capsys):
    import db
    from scripts import refresh_scenario_state as cli
    assert cli.main([])==1
    assert "POSTGRES_REQUIRED" in capsys.readouterr().out
    monkeypatch.setattr(db,"engine",Mock())
    db.engine.dialect.name="postgresql"
    from services import scenario_refresh_operations as operations
    monkeypatch.setattr(operations, "inspect_freshness", lambda **kw: dict(
        health="MISSING", attention_required=True, information_cutoff_at=None))
    monkeypatch.setattr(svc,"refresh_and_store",Mock(side_effect=svc.StateRefreshOperationError("PERSISTENCE_FAILED")))
    assert cli.main([])==1
    assert "PERSISTENCE_FAILED" in capsys.readouterr().out


def test_cli_malformed_database_configuration_never_prints_url():
    import os
    from pathlib import Path
    import subprocess
    import sys
    backend = Path(__file__).resolve().parents[1]
    result = subprocess.run(
        [sys.executable, "-B", "-m", "scripts.refresh_scenario_state"],
        cwd=backend, env=dict(os.environ, DATABASE_URL="private-config-sentinel"),
        capture_output=True, text=True, timeout=30,
    )
    assert result.returncode == 1
    assert json.loads(result.stdout)["code"] == "CONFIGURATION_OR_SCHEDULE_FAILED"
    assert not result.stderr and "private-config-sentinel" not in result.stdout


def test_seven_day_boundary_and_explicit_policy(scenario_state):
    snapshot,_,_=scenario_state
    cutoff=datetime.fromisoformat(snapshot["information_cutoff_at"])
    policy=svc.ServingPolicy(max_session_lag=10,max_age_days=7)
    assert svc.serving_age(snapshot,now=cutoff+timedelta(days=7),policy=policy)["serving_age_seconds"]==7*86400
    with pytest.raises(svc.StateUnavailableError,match="EXPIRED_CALENDAR"):
        svc.serving_age(snapshot,now=cutoff+timedelta(days=7,microseconds=1),policy=policy)


@pytest.mark.parametrize("when,reason",[
    ("2026-11-26T20:00:00-05:00","NON_TRADING_DAY"),
    ("2026-11-27T19:00:00-05:00","OUTSIDE_ET_REFRESH_WINDOW"),
])
def test_scheduled_run_skips_without_providers(monkeypatch,when,reason):
    from services.scenario_refresh_operations import scheduled_session
    assert scheduled_session(datetime.fromisoformat(when)) == (None, reason)


def test_scheduler_skips_current_and_retries_previous_session(monkeypatch):
    from services import scenario_refresh_operations as operations
    now=datetime.fromisoformat("2026-11-27T20:00:00-05:00")
    health=dict(health="CURRENT", attention_required=False, information_cutoff_at="2026-11-27T18:00:00Z")
    monkeypatch.setattr(operations,"inspect_freshness",lambda **kw:health)
    refresh=Mock(return_value={"snapshot_id":1})
    monkeypatch.setattr(svc,"refresh_and_store",refresh)
    assert operations.run_operation(now=now,scheduled=True)[0]["status"]=="ALREADY_CURRENT"
    refresh.assert_not_called()
    health["information_cutoff_at"]="2026-11-25T21:00:00Z"
    assert operations.run_operation(now=now,scheduled=True)[0]["status"]=="UNCHANGED_CUTOFF"
    refresh.assert_called_once()
