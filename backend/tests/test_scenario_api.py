"""Exercise actual HTTP validation and Ridge response serialization."""
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

import app
from ridge_scenario_engine import RidgeScenarioEngine

BOUNDS = {
    'fed_funds_change_bps': (-100, 100), 'cpi_surprise_pct': (-2, 2),
    'oil_change_pct': (-30, 30), 'gdp_surprise_pct': (-5, 5),
    'unemployment_change_pct': (-2, 2), 'pmi_change': (-10, 10),
    'dxy_change_pct': (-10, 10), 'vix_change_points': (-50, 100),
}


@pytest.fixture
def client(scenario_state):
    with TestClient(app.app) as client:
        yield client


@pytest.mark.parametrize('field,limits', BOUNDS.items())
def test_each_input_accepts_both_boundaries(client, field, limits):
    for value in limits:
        response = client.post('/api/scenario/run', json={field: value})
        assert response.status_code == 200, response.text
        assert response.json()['context']['neutral_inputs'] is False


@pytest.mark.parametrize('field,limits', BOUNDS.items())
def test_each_input_rejects_outside_bounds_without_running_model(client, monkeypatch, field, limits):
    engine = Mock(side_effect=AssertionError('invalid requests must not reach inference'))
    monkeypatch.setattr(app, 'run_scenario_engine', engine)
    for value in [limits[0] - 0.01, limits[1] + 0.01, None, True, '5', 'NaN', 'Infinity']:
        response = client.post('/api/scenario/run', json={field: value})
        assert response.status_code == 422, (field, value, response.text)
    engine.assert_not_called()


@pytest.mark.parametrize('payload', [{'oil_change_typo': 10}, {'vix_change_pct': 25}, [], 'invalid'])
def test_malformed_contract_is_rejected(client, payload):
    assert client.post('/api/scenario/run', json=payload).status_code == 422


def test_invalid_json_is_rejected(client):
    assert client.post('/api/scenario/run', content='{broken', headers={'Content-Type': 'application/json'}).status_code == 422


def test_neutral_and_changed_scenarios_return_real_model_results(client):
    neutral = client.post('/api/scenario/run', json={})
    assert neutral.status_code == 200
    baseline = neutral.json()
    assert all(value == 0 for value in baseline['asset_deltas'].values())
    assert all(value == 0 for value in baseline['sector_impacts'].values())
    assert set(baseline['asset_contributions']) == set(baseline['asset_deltas'])
    for asset, details in baseline['asset_contributions'].items():
        assert len(details['contributions']) == 8
        assert details['contribution_sum'] == 0
        assert details['displayed_total'] == baseline['asset_deltas'][asset]
    changed = client.post('/api/scenario/run', json={'oil_change_pct': 25})
    assert changed.status_code == 200
    result = changed.json()
    assert result['asset_deltas']['oil'] > 0
    assert result['sector_impacts']['energy'] > 0
    assert result['context'] == {**baseline['context'], 'neutral_inputs': False}
    assert result['context']['baseline_date'] == '2024-07-03'
    assert result['context']['horizon_trading_days'] == 21
    assert 'research confidence' not in result['summary']
    assert set(result['asset_confidence']) == set(result['asset_deltas'])
    for asset, details in result['asset_confidence'].items():
        assert details['walk_forward_mae'] >= 0
        assert details['walk_forward_rows'] > 0
        assert details['state_freshness']['state_sample_date'] == result['context']['baseline_date']
        assert details['warnings']['model_performance']
        assert details['walk_forward_mae'] == baseline['asset_confidence'][asset]['walk_forward_mae']
    for asset, details in result['asset_contributions'].items():
        assert len(details['contributions']) == 8
        assert details['reconciliation_error'] <= details['reconciliation_tolerance']
        assert details['display_reconciliation_error'] <= details['display_rounding_tolerance']
        assert details['displayed_total'] == result['asset_deltas'][asset]
        oil = next(row for row in details['contributions'] if row['input_key'] == 'oil_change_pct')
        assert oil['submitted_value'] == 25
        assert oil['input_unit'] == 'percent'


    details = result['calculation_details']
    assert details['model_version'] == 'scenario-playground-all-target-ridge-v1'
    assert details['bundle_version'] == 'scenario-playground-ridge-v1.0.0'
    assert details['baseline_date'] == result['context']['baseline_date']
    assert details['horizon_trading_days'] == result['context']['horizon_trading_days']
    assert details['submitted_inputs']['oil_change_pct'] == {
        'label': 'Oil Price Change', 'value': 25.0, 'unit': 'percent',
    }
    oil = details['targets']['oil']
    assert oil['difference'] == pytest.approx(
        oil['scenario_prediction'] - oil['baseline_prediction']
    )
    assert result['asset_deltas']['oil'] == round(oil['difference'], 2)


def test_state_warnings_are_structured_and_deduplicated(client):
    response = client.post('/api/scenario/run', json={})
    assert response.status_code == 200
    warnings = response.json()['warnings']
    identities = {(warning['code'], warning['message']) for warning in warnings}
    assert len(identities) == len(warnings)
    assert all(warning['severity'] in {'low', 'medium', 'high'} for warning in warnings)



def test_research_confidence_uses_shocks_from_the_displayed_run(client):
    response = client.post('/api/scenario/run', json={'vix_change_points': 100})
    assert response.status_code == 200, response.text
    confidence = response.json()['asset_confidence']
    for details in confidence.values():
        assert details['overall_research_confidence'] == 'OUTSIDE_HISTORICAL_SUPPORT'
        assert 'vix_change_points' in details['input_range']['outside_scenario_inputs']


def test_mixed_shock_contributions_include_positive_and_negative_associations(client):
    response = client.post(
        '/api/scenario/run',
        json={
            'fed_funds_change_bps': -25,
            'oil_change_pct': 5,
            'vix_change_points': 10,
        },
    )
    assert response.status_code == 200, response.text
    details = response.json()['asset_contributions']['sp500']
    values = [row['contribution'] for row in details['contributions']]
    assert any(value > 0 for value in values)
    assert any(value < 0 for value in values)
    assert abs(sum(values) - details['unrounded_total']) <= 1e-9


def test_missing_model_returns_actionable_service_unavailable(client, monkeypatch, tmp_path):
    engine = RidgeScenarioEngine(tmp_path / 'missing-bundle')
    monkeypatch.setattr(app, 'run_scenario_engine', engine.predict)
    response = client.post('/api/scenario/run', json={})
    assert response.status_code == 503
    assert 'model bundle' in response.json()['detail'].lower()
    assert str(tmp_path) not in response.text


def test_missing_state_returns_actionable_service_unavailable(client,monkeypatch):
    from services.scenario_state_service import StateUnavailableError
    monkeypatch.setattr(app,"run_scenario_engine",Mock(side_effect=StateUnavailableError("NO_COMPATIBLE_SNAPSHOT")))
    response=client.post("/api/scenario/run",json={})
    assert response.status_code==503 and "market state" in response.json()["detail"]
