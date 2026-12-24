from datetime import date, datetime, timedelta, timezone

import numpy as np
import pytest

from backtest_volatility import build, out_of_sample, partial_corr, r2


@pytest.fixture
def series():
    rng = np.random.default_rng(3)
    known, news, noise = rng.normal(size=(3, 300))
    return known, news, noise


def test_partial_corr_ignores_what_was_already_known(series):
    known, news, noise = series
    target = known + 0.3 * noise
    echo = known + 0.3 * news  # se parece al objetivo solo porque copia lo ya sabido
    assert np.corrcoef(echo, target)[0, 1] > 0.8
    assert abs(partial_corr(echo, target, known[:, None])) < 0.15


def test_partial_corr_finds_real_information(series):
    known, news, noise = series
    assert partial_corr(news, known + news + noise, known[:, None]) > 0.5


def test_out_of_sample_only_rewards_real_predictors(series):
    known, news, noise = series
    target = known + 0.5 * noise
    assert r2(target, out_of_sample(target, known[:, None])) > 0.6
    assert r2(target, out_of_sample(target, news[:, None])) < 0.05


def test_out_of_sample_never_sees_the_future(series):
    known, _, noise = series
    target = known + noise
    changed = target.copy()
    changed[200:] = 99.0
    before = out_of_sample(target, known[:, None])[:201]
    after = out_of_sample(changed, known[:, None])[:201]
    np.testing.assert_array_equal(before, after)


def test_predictors_do_not_depend_on_the_target_day():
    calendar = [date(2026, 1, 1) + timedelta(days=i) for i in range(60)]
    rng = np.random.default_rng(0)

    def bars():
        return {d: {"open": 100.0, "high": 101 + rng_i, "low": 99.0, "close": 100.0}
                for d, rng_i in zip(calendar, rng_values)}

    rng_values = rng.uniform(0, 3, 60)
    days = calendar[25:50]
    wti = [(datetime(2026, 1, 1, tzinfo=timezone.utc) + timedelta(hours=h), 0, 80 + h / 1000)
           for h in range(24 * 60)]
    labels = {"a": "bullish", "b": "neutral", "c": "bearish"}
    args = ({d: {"medios": 10, "hechos": 5} for d in days},
            {d: [{"title": t} for t in labels] for d in days}, labels, {})
    ovx = {d: {"close": 40.0} for d in calendar}

    original = build(days, *args, bars(), ovx, wti)
    altered_bars = bars()
    altered_bars[days[-1]]["high"] = 150.0  # un dia extremo...
    ovx_altered = {**ovx, days[-1]: {"close": 90.0}}
    altered = build(days, *args, altered_bars, ovx_altered, wti)

    assert altered["y_rango"][-1] > original["y_rango"][-1]  # ...cambia lo que se pronostica,
    for key in original:                                     # pero no los datos para pronosticarlo
        if not key.startswith(("y_", "rango")):
            assert altered[key][-1] == original[key][-1], key
