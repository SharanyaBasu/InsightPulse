"""Non-finite error inputs must remain HTTP 422, never a serialization failure."""
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

from app import _json_safe_validation_detail


@pytest.mark.parametrize("value,expected", [
    (float("nan"), "nan"), (float("inf"), "inf"),
    (float("-inf"), "-inf"), (1.5, 1.5), (0, 0),
    (None, None), ("NaN", "NaN"), (True, True),
])
def test_validation_detail_preserves_finite_values_and_sanitizes_nonfinite(value, expected):
    result = _json_safe_validation_detail({"input": [value], "loc": ["body", "oil_change_pct"]})
    assert result == {"input": [expected], "loc": ["body", "oil_change_pct"]}
    json.dumps(result, allow_nan=False)


def test_actual_http_validation_without_network_or_database_access():
    # Windows creates an internal socketpair when starting an event loop. Create
    # that loop first in an isolated process, then forbid ALL socket connections
    # before importing the application and issuing in-process ASGI requests.
    script = r'''
import asyncio
import json
import socket
from unittest.mock import Mock, patch

def forbidden(*args, **kwargs):
    raise AssertionError("Network/database access forbidden")

async def check():
    with patch.object(socket.socket, "connect", forbidden), patch.object(socket.socket, "connect_ex", forbidden):
        import httpx
        from sqlalchemy.engine import Engine
        import app
        inference = Mock(side_effect=AssertionError("Invalid input reached inference"))
        fields = (
            "fed_funds_change_bps", "cpi_surprise_pct", "oil_change_pct",
            "gdp_surprise_pct", "unemployment_change_pct", "pmi_change",
            "dxy_change_pct", "vix_change_points",
        )
        cases = [(f'{{"{field}": {token}}}', field)
                 for field in fields
                 for token in ("NaN", "Infinity", "-Infinity", "1e309", "-1e309")]
        cases.extend([
            ('{"oil_change_pct": 31}', "oil_change_pct"),
            ('{"oil_change_pct": "5"}', "oil_change_pct"),
            ('{"oil_change_pct": true}', "oil_change_pct"),
            ('{"oil_change_pct": null}', "oil_change_pct"),
            ('{"unknown": {"nested": [NaN, Infinity]}}', "unknown"),
            ('{"vix_change_pct": NaN}', None),
            ('{broken', None),
            ('[]', None),
        ])
        with patch.object(Engine, "connect", forbidden), patch.object(app, "run_scenario_engine", inference):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app.app, raise_app_exceptions=False), base_url="http://isolated") as client:
                for body, field in cases:
                    response = await client.post("/api/scenario/run", content=body, headers={"Content-Type": "application/json"})
                    assert response.status_code == 422, (body, response.status_code, response.text)
                    payload = response.json()
                    assert set(payload) == {"detail"}
                    assert isinstance(payload["detail"], list) and payload["detail"]
                    assert all({"loc", "msg", "type"} <= set(error) for error in payload["detail"])
                    if field:
                        assert any(field in error["loc"] for error in payload["detail"])
                    json.dumps(payload, allow_nan=False)
            inference.assert_not_called()
        print(f"{len(cases)} HTTP validation cases passed; inference/network/database calls: 0")

asyncio.run(check())
'''
    env = dict(os.environ, PYTHON_DOTENV_DISABLED="1", DATABASE_URL="sqlite://",
               PYTHONDONTWRITEBYTECODE="1")
    result = subprocess.run(
        [sys.executable, "-B", "-c", script], cwd=Path(__file__).resolve().parents[1],
        env=env, capture_output=True, text=True, timeout=90,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "48 HTTP validation cases passed; inference/network/database calls: 0" in result.stdout
