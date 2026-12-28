"""Daily dashboard worker tests: isolated SQLite, fake operations, no providers."""
from datetime import date, datetime
import json
import os
from pathlib import Path
import shutil
import subprocess
from unittest.mock import Mock

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
import yaml

import db as database_module
from models import (CalculatedMetric, CryptoQuote, EquityQuote, IngestionRun,
                    MacroData, MarketData, MarketState, MarketSummary, SourceObservation)
from services import dashboard_refresh as worker
from services.dashboard_errors import DashboardDataError

NOW = datetime.fromisoformat("2026-11-30T08:00:00-05:00")


@pytest.fixture
def stored():
    engine = create_engine("sqlite://")
    models = (MarketData, MacroData, EquityQuote, CryptoQuote, IngestionRun,
              CalculatedMetric, MarketState, MarketSummary, SourceObservation)
    for model in models: model.__table__.create(engine)
    factory = sessionmaker(bind=engine)
    with factory.begin() as db:
        fields = set(MarketData.__table__.columns.keys()) - {"id", "date"}
        db.add(MarketData(date=date(2026,11,27), **{key:1.0 for key in fields}))
        db.add(MacroData(date=date(2026,11,25),cpi=300,unemployment=4,fed_funds_rate=4,gdp=100,two_year_yield=4,ten_year_yield=4))
        for key, day in {"CPI":"2026-10-01", "Unemployment":"2026-10-01", "Fed_Funds_Rate":"2026-10-01",
                         "GDP":"2026-07-01", "DGS2":"2026-11-25", "DGS10":"2026-11-25"}.items():
            db.add(SourceObservation(metric=key,observed_on=date.fromisoformat(day)))
        for model, symbols in ((EquityQuote,worker.FINNHUB_SYMBOLS),(CryptoQuote,worker.CRYPTO_SYMBOLS)):
            for symbol in symbols:db.add(model(symbol=symbol,price=1,timestamp=datetime(2026,11,30,3)))
        for job in worker.JOBS.values():
            db.add(IngestionRun(job_name=job,status="success",finished_at=datetime(2026,11,30,3)))
        db.add(CalculatedMetric(metric_name="test",value=1,created_at=datetime(2026,11,30,4)))
        db.add(MarketState(date=date(2026,11,29),data={}))
        db.add(MarketSummary(date=date(2026,11,29),summary={"validation":{"status":"verified"}}))
    yield factory
    engine.dispose()


def health(current=False):
    return dict(status="CURRENT" if current else "BEHIND", attention_required=False,
                components={key:{"current":current} for key in (*worker.JOBS,"calculated_metrics","market_state","market_summary")},
                due={key:not current for key in worker.JOBS})


def operations():
    return {key:Mock(return_value={"validation":{"status":"verified"}} if key=="market_summary" else
        {"market_state":{}} if key=="market_state" else 52 if key=="calculated_metrics" else [1])
        for key in (*worker.JOBS,"calculated_metrics","market_state","market_summary")}


def test_actual_stored_dates_support_weekend_and_monthly_lags(stored):
    result=worker.inspect_dashboard(now=NOW,session_factory=stored)
    assert result["status"]=="CURRENT" and not result["attention_required"]
    assert result["period"]=="2026-11-29" and result["expected_market_date"]=="2026-11-27"
    assert not any(result["due"].values())
    assert result["components"]["macro_data"]["original_observation_dates"]["CPI"]=="2026-10-01"


@pytest.mark.parametrize("kind",["market","macro","crypto","summary","metrics","future"])
def test_freshness_uses_actual_component_dates_and_not_log_success(stored,kind):
    with stored.begin() as db:
        if kind=="market": db.query(MarketData).update({MarketData.date:date(2026,11,20)})
        elif kind=="macro": db.get(SourceObservation,"CPI").observed_on=date(2026,7,1)
        elif kind=="crypto": db.query(CryptoQuote).update({CryptoQuote.timestamp:datetime(2026,11,28)})
        elif kind=="summary": db.query(MarketSummary).delete()
        elif kind=="metrics": db.query(CalculatedMetric).update({CalculatedMetric.created_at:datetime(2026,11,27)})
        else: db.query(CryptoQuote).update({CryptoQuote.timestamp:datetime(2026,12,1)})
    result=worker.inspect_dashboard(now=NOW,session_factory=stored)
    assert result["status"]=="BEHIND" and result["attention_required"]


def test_post_commit_log_failure_cannot_hide_new_inputs_from_metrics(stored):
    with stored.begin() as db:
        db.query(IngestionRun).update({IngestionRun.finished_at:datetime(2026,11,20)})
        db.query(CalculatedMetric).update({CalculatedMetric.created_at:datetime(2026,11,27)})
    result=worker.inspect_dashboard(now=NOW,session_factory=stored)
    assert not result["components"]["calculated_metrics"]["current"]


def test_metric_watermark_uses_early_close_not_fixed_16_et(stored):
    with stored.begin() as db:
        for model in (CryptoQuote,EquityQuote):
            db.query(model).update({model.timestamp:datetime(2026,11,27,18,5)})
        db.query(IngestionRun).update({IngestionRun.finished_at:datetime(2026,11,27,18,5)})
        db.query(CalculatedMetric).update({CalculatedMetric.created_at:datetime(2026,11,27,18,10)})
    result=worker.inspect_dashboard(now=datetime.fromisoformat("2026-11-27T13:15:00-05:00"),session_factory=stored)
    assert result["components"]["calculated_metrics"]["current"]


def test_check_is_read_only_and_does_not_use_operations(stored):
    callbacks=operations()
    result,code=worker.run_dashboard(now=NOW,check_only=True,session_factory=stored,operations=callbacks)
    assert code==0 and result["status"]=="FRESHNESS_CHECK"
    assert all(not fn.called for fn in callbacks.values())


def test_missing_storage_is_sanitized_without_retrieval():
    result=worker.inspect_dashboard(now=NOW,session_factory=Mock(side_effect=RuntimeError("secret database URL")))
    assert result["status"]=="UNAVAILABLE" and "secret" not in json.dumps(result)


@pytest.mark.parametrize("instant,allowed",[
    ("2026-07-07T00:35:00Z",True), ("2026-11-28T00:35:00Z",False),
    ("2026-11-28T01:35:00Z",True), ("2026-11-28T03:59:59-05:00",False),
    ("2026-11-28T23:59:59-05:00",True), ("2026-03-10T00:35:00Z",True),
])
def test_summer_winter_and_delayed_job_window(monkeypatch,instant,allowed):
    before=health()
    monkeypatch.setattr(worker,"inspect_dashboard",Mock(side_effect=[before,health(True)]))
    callbacks=operations()
    result,code=worker.run_dashboard(now=datetime.fromisoformat(instant),scheduled=True,operations=callbacks)
    assert code==0
    assert callbacks["market_data"].called==allowed
    assert (result["status"]=="SKIPPED_OUTSIDE_WINDOW")== (not allowed)


def test_complete_run_then_repeat_skips_providers_and_gemini(monkeypatch):
    monkeypatch.setattr(worker,"inspect_dashboard",Mock(side_effect=[health(),health(True),health(True),health(True)]))
    callbacks=operations()
    assert worker.run_dashboard(now=NOW,operations=callbacks)[0]["status"]=="SUCCESS"
    assert worker.run_dashboard(now=NOW,operations=callbacks)[0]["status"]=="ALREADY_CURRENT"
    assert all(fn.call_count==1 for fn in callbacks.values())


def test_partial_failure_keeps_independent_sources_and_skips_paid_derived_work(monkeypatch):
    monkeypatch.setattr(worker,"inspect_dashboard",lambda **kw:health())
    callbacks=operations();callbacks["market_data"].side_effect=RuntimeError("secret token URL")
    result,code=worker.run_dashboard(now=NOW,operations=callbacks)
    assert code==1 and result["status"]=="PARTIAL_FAILURE"
    assert callbacks["macro_data"].called and callbacks["crypto_quotes"].called
    assert not callbacks["market_summary"].called and not callbacks["calculated_metrics"].called
    assert "secret" not in json.dumps(result)


def test_logging_failure_is_not_misrepresented_as_rollback(monkeypatch):
    monkeypatch.setattr(worker,"inspect_dashboard",lambda **kw:health())
    callbacks=operations();callbacks["macro_data"].side_effect=DashboardDataError("LOG_FAILED_AFTER_COMMIT")
    result,code=worker.run_dashboard(now=NOW,operations=callbacks)
    assert code==1 and result["operations"]["macro_data"]["status"]=="LOGGING_FAILED_AFTER_COMMIT"
    assert not callbacks["market_summary"].called


def test_daily_summary_cache_is_preserved_when_other_data_changes(monkeypatch):
    before=health();before["components"]["market_summary"]["current"]=True
    monkeypatch.setattr(worker,"inspect_dashboard",Mock(side_effect=[before,health(True)]))
    callbacks=operations()
    assert worker.run_dashboard(now=NOW,operations=callbacks)[1]==0
    callbacks["market_summary"].assert_not_called()


def test_weekend_only_refreshes_crypto_and_derived_components(monkeypatch):
    before=health(True)
    before["due"]["crypto_quotes"]=True
    before["components"]["market_summary"]["current"]=False
    monkeypatch.setattr(worker,"inspect_dashboard",Mock(side_effect=[before,health(True)]))
    callbacks=operations()
    assert worker.run_dashboard(now=NOW,operations=callbacks)[1]==0
    for name in ("market_data","macro_data","equity_quotes"):callbacks[name].assert_not_called()
    callbacks["crypto_quotes"].assert_called_once()
    callbacks["market_summary"].assert_called_once()


def test_holiday_calendar_does_not_invent_new_trading_or_fed_observations(stored):
    result=worker.inspect_dashboard(now=datetime.fromisoformat("2026-11-26T21:00:00-05:00"),session_factory=stored)
    assert result["expected_market_date"]==result["expected_fed_business_date"]=="2026-11-25"


def test_schema_prerequisite_failure_stops_before_operations(monkeypatch):
    monkeypatch.setattr(worker,"inspect_dashboard",lambda **kw:dict(status="UNAVAILABLE",attention_required=True))
    callbacks=operations()
    assert worker.run_dashboard(now=NOW,operations=callbacks)[1]==1
    assert not any(fn.called for fn in callbacks.values())


def test_default_callbacks_do_not_load_a_model_or_call_providers_when_current(monkeypatch):
    import app, data_fetcher, ridge_scenario_engine
    blocked=Mock(side_effect=AssertionError("No providers, paid summaries or model loading"))
    for name in ("get_market_data","get_macro_data","get_equity_quotes","get_crypto_quotes","get_calculated_metrics"):
        monkeypatch.setattr(data_fetcher,name,blocked)
    monkeypatch.setattr(app,"compute_daily",blocked)
    monkeypatch.setattr(app,"summary_daily",blocked)
    monkeypatch.setattr(ridge_scenario_engine,"_load_runtime",blocked)
    monkeypatch.setattr(worker,"inspect_dashboard",lambda **kw:health(True))
    assert worker.run_dashboard(now=NOW)[0]["status"]=="ALREADY_CURRENT"
    blocked.assert_not_called()


def test_fallback_summary_is_disclosed_without_paid_regeneration(stored,monkeypatch,capsys):
    from scripts import refresh_dashboard as cli
    with stored.begin() as db:
        row=db.query(MarketSummary).one();row.summary={"validation":{"status":"fallback"}}
    result,code=worker.run_dashboard(now=NOW,check_only=True,session_factory=stored)
    assert code==0 and result["freshness"]["components"]["market_summary"]["validation"]=="fallback"
    engine=Mock();engine.dialect.name="postgresql"
    monkeypatch.setattr(database_module,"engine",engine)
    monkeypatch.setattr(worker,"run_dashboard",lambda **kw:(result,code))
    assert cli.main(["--check-only"])==0
    assert "::warning::" in capsys.readouterr().out


@pytest.mark.parametrize("code",[0,1,2])
def test_cli_exit_codes_and_safe_annotations(monkeypatch,capsys,code):
    from scripts import refresh_dashboard as cli
    engine=Mock();engine.dialect.name="postgresql"
    monkeypatch.setattr(database_module,"engine",engine)
    monkeypatch.setattr(worker,"run_dashboard",lambda **kw:({"status":"FRESHNESS_CHECK"},code))
    assert cli.main(["--check-only"])==code
    output=capsys.readouterr().out
    assert json.loads(output.splitlines()[0])["status"]=="FRESHNESS_CHECK"
    assert ("::error::" in output)==bool(code)


def test_cli_rejects_sqlite_and_sanitizes_unexpected_failure(monkeypatch,capsys):
    from scripts import refresh_dashboard as cli
    assert cli.main([])==1
    assert "POSTGRES_REQUIRED" in capsys.readouterr().out
    engine=Mock();engine.dialect.name="postgresql"
    monkeypatch.setattr(database_module,"engine",engine)
    monkeypatch.setattr(worker,"run_dashboard",Mock(side_effect=RuntimeError("secret private URL")))
    assert cli.main([])==1 and "secret" not in capsys.readouterr().out


@pytest.mark.parametrize("schedule,manual,event,expected",[
    ("49 12 * * *","","schedule","--check-only"),
    ("35 0,1,2 * * *","","schedule","--scheduled"),
    ("","check","workflow_dispatch","--check-only"),
    ("","refresh","workflow_dispatch","scripts.refresh_dashboard\n"),
])
def test_workflow_structure_bash_routing_and_independence(schedule,manual,event,expected):
    root=Path(__file__).resolve().parents[2]
    doc=yaml.load((root/".github/workflows/dashboard-refresh.yml").read_text(encoding="utf-8"),Loader=yaml.BaseLoader)
    assert doc["concurrency"]=={"group":"dashboard-refresh","cancel-in-progress":"false"}
    assert doc["permissions"]=={"contents":"read"}
    job=doc["jobs"]["refresh"]
    assert "default_branch" in job["if"] and "DASHBOARD_REFRESH_ENABLED" in job["if"] and "needs" not in job
    assert job["env"]["TZ"]=="America/New_York" and job["env"]["PYTHON_DOTENV_DISABLED"]=="1"
    step=job["steps"][-1]
    assert step["env"]["DATABASE_URL"]=="${{ secrets.DASHBOARD_DATABASE_URL }}"
    assert not any(word in step["run"] for word in ("migrate_","backup","restore_","scenario_state"))
    assert job["steps"][-2]["run"]=="python -m pip install -r requirements.txt"
    bash=shutil.which("bash") or ("C:/Program Files/Git/bin/bash.exe" if Path("C:/Program Files/Git/bin/bash.exe").exists() else None)
    if not bash:pytest.skip("Bash unavailable")
    script=step["run"]
    parsed=subprocess.run([bash,"--noprofile","--norc","-n"],input=script,text=True,capture_output=True,timeout=15)
    assert parsed.returncode==0,parsed.stderr
    script="python() { printf '%s\\n' \"$*\"; }\n"+script
    result=subprocess.run([bash,"--noprofile","--norc","-e"],input=script,text=True,capture_output=True,timeout=15,
        env=dict(os.environ,DATABASE_URL="synthetic",EVENT_NAME=event,EVENT_SCHEDULE=schedule,MANUAL_MODE=manual))
    assert result.returncode==0 and expected in result.stdout,result.stderr


def test_optional_feeds_allow_daily_analytics_and_preserve_missing_data(stored, monkeypatch):
    monkeypatch.setenv("OPTIONAL_QUOTE_FEEDS", "1")
    monkeypatch.delenv("COINGECKO_API_KEY", raising=False)
    monkeypatch.delenv("FINNHUB_API_KEY", raising=False)
    with stored.begin() as db:
        db.query(EquityQuote).delete()
        db.query(MarketSummary).delete()
        db.query(CryptoQuote).update({CryptoQuote.timestamp: datetime(2026, 10, 1)})
    callbacks = operations()
    receipt, _ = worker.run_dashboard(now=NOW, session_factory=stored, operations=callbacks)
    for kind in ("crypto_quotes", "equity_quotes"):
        assert receipt["operations"][kind]["status"] == "NOT_CONFIGURED"
        assert kind not in receipt["freshness"]["behind"]
        callbacks[kind].assert_not_called()
    callbacks["market_summary"].assert_called_once()
    from services.calculation_service import calculate_metrics
    with stored() as db:
        metrics, inspected = calculate_metrics(db)
        assert inspected == 2
        ratio = next(m for m in metrics if m["metric_name"] == "btc_eth_ratio")
        assert "market_data" in ratio["source_dependencies"]
    monkeypatch.setenv("FINNHUB_API_KEY", "configured")
    plan = worker.inspect_dashboard(now=NOW, session_factory=stored)
    assert "equity_quotes" in plan["behind"] and plan["due"]["equity_quotes"]


def test_transient_empty_yahoo_download_retries_only_that_symbol(monkeypatch):
    import pandas as pd
    from providers import yahoo_provider
    frame = pd.DataFrame({"Close":[5.0]})
    fetch = Mock(side_effect=[pd.DataFrame(), frame])
    monkeypatch.setattr(yahoo_provider.yf, "download", fetch)
    monkeypatch.setattr(yahoo_provider.time, "sleep", lambda _: None)
    assert yahoo_provider.download_history("^VIX") is frame
    assert fetch.call_count == 2
