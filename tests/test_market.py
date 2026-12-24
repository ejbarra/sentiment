from datetime import date, datetime, timedelta, timezone
from unittest.mock import patch

import pytest
import requests

from main import print_report
from market import current_volatility, expected_range
from nodes.aggregator import rolling_signal

# 100 dias: OVX alterna entre 30 (al dia siguiente, rango 1 %) y 90 (rango 5 %).
DAYS = [date(2026, 1, 1) + timedelta(days=i) for i in range(100)]
OVX = {d: {"close": 30.0 if i % 2 else 90.0} for i, d in enumerate(DAYS)}
USO = {d: {"high": 105.0 if i % 2 else 101.0, "low": 100.0} for i, d in enumerate(DAYS)}
AFTER = datetime(2026, 6, 1, tzinfo=timezone.utc)


def test_uses_the_day_after_similar_ovx_levels():
    calm = expected_range(OVX, USO, AFTER)
    assert (calm["ovx"], calm["typical_range_pct"], calm["high_range_pct"]) == (30.0, 1.0, 1.0)

    last = DAYS[-1]
    tense = expected_range({d: v for d, v in OVX.items() if d != last}, USO, AFTER)
    assert (tense["ovx"], tense["typical_range_pct"]) == (90.0, 5.0)


@pytest.mark.parametrize("hour_utc,expected_day", [(15, DAYS[-2]), (22, DAYS[-1])])
def test_unfinished_session_is_ignored(hour_utc, expected_day):
    now = datetime.combine(DAYS[-1], datetime.min.time(), timezone.utc) + timedelta(hours=hour_utc)
    assert expected_range(OVX, USO, now)["ovx_date"] == expected_day.isoformat()


def test_too_little_history():
    few = DAYS[:20]
    assert expected_range({d: OVX[d] for d in few}, {d: USO[d] for d in few}, AFTER) is None


@patch("market.requests.get", side_effect=requests.exceptions.ConnectionError())
def test_market_data_failure_does_not_break_the_report(mock_get, capsys):
    assert current_volatility() is None
    print_report({"market_volatility": None, "rolling": rolling_signal([])})
    assert "not available" in capsys.readouterr().out


def test_report_shows_volatility_even_without_news(capsys):
    print_report({"market_volatility": expected_range(OVX, USO, AFTER), "rolling": rolling_signal([])})
    out = capsys.readouterr().out
    assert "NO DATA" in out
    assert "OVX 30.0" in out and "typically 1.0%" in out
