import pandas as pd
import pytest

from overview_service import _equity_trend_signals, _sentiment_drivers


def test_drivers_preserve_inverse_vix_sign_and_rank_by_absolute_group_score():
    groups = pd.DataFrame([{"vol": 1.26, "equities": -1.45, "credit": 0.4, "fx": -0.93, "bonds": float("nan")}])
    assert _sentiment_drivers(groups) == ["Equities z -1.45", "Inverse VIX z +1.26", "FX z -0.93"]


@pytest.mark.parametrize("close, label", [(102, "Bullish"), (98, "Bearish"), (100, "Neutral")])
def test_equity_trend_exposes_the_same_trailing_average(close, label):
    prices = pd.Series([300] * 10 + [100] * 49 + [close])
    result = _equity_trend_signals(prices)
    assert result["equity_trend"] == label
    assert result["sp500_sma_50d"] == pytest.approx((4900 + close) / 50)


def test_above_threshold_return_below_average_is_still_neutral():
    result = _equity_trend_signals(pd.Series([120] * 54 + [100] * 5 + [103]))
    assert result["equity_trend"] == "Neutral"
    assert result["sp500_sma_50d"] > 103


def test_unavailable_history_does_not_invent_an_average():
    assert _equity_trend_signals(None) == {"equity_trend": "Neutral", "sp500_sma_50d": None}
