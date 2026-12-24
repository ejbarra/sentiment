from datetime import date, datetime, timedelta, timezone

import pytest

from backtest import build_rows, daily_score, evaluate, known_at, pct, price_at
from nodes.price_news import tells_price

NOON = datetime(2026, 9, 10, 12, tzinfo=timezone.utc)
HOUR = timedelta(hours=1)


def test_price_at_never_uses_an_unfinished_bar():
    # La vela de las 12:00 cierra a las 13:00: a las 12:30 todavia no se conoce.
    bars = [(NOON - HOUR, 0, 100.0), (NOON, 0, 200.0)]
    assert price_at(bars, NOON) == 100.0
    assert price_at(bars, NOON + HOUR / 2) == 100.0
    assert price_at(bars, NOON + HOUR) == 200.0


@pytest.mark.parametrize("published,known", [
    # Medianoche de California = solo se sabe el dia: cuenta desde que ese dia termina.
    ((2026, 1, 7, 8, 0, 0), datetime(2026, 1, 8, 8, tzinfo=timezone.utc)),
    ((2026, 7, 7, 7, 0, 0), datetime(2026, 7, 8, 7, tzinfo=timezone.utc)),
    ((2026, 3, 8, 8, 0, 0), datetime(2026, 3, 9, 7, tzinfo=timezone.utc)),  # cambio de horario
    # Hora real: se respeta.
    ((2026, 7, 7, 8, 0, 0), datetime(2026, 7, 7, 8, tzinfo=timezone.utc)),
    ((2026, 12, 24, 16, 40, 5), datetime(2026, 12, 24, 16, 40, 5, tzinfo=timezone.utc)),
])
def test_headline_without_time_is_known_only_after_its_day(published, known):
    assert known_at({"published_parsed": (*published, 0, 0, 0)}) == known


def test_price_at_ignores_stale_prices():
    assert price_at([(NOON - 48 * HOUR, 0, 100.0)], NOON) is None


def test_pct():
    assert pct(100, 110) == pytest.approx(10)
    assert pct(None, 110) is None


def test_daily_score_needs_three_headlines():
    labels = {"a": "bullish", "b": "bullish", "c": "bearish"}
    articles = [{"title": t} for t in labels]
    assert daily_score(articles[:2], labels, {}) is None
    assert daily_score(articles, labels, {}) == pytest.approx(2 / 3, abs=1e-3)
    # a y b son el mismo hecho: cuentan una vez y empatan con c.
    assert daily_score(articles, labels, {"a": "a", "b": "a", "c": "c"}) == 0


def test_daily_score_leaves_out_headlines_without_effect():
    labels = {"a": "bullish", "b": "bullish", "c": "bullish", "d": "none", "e": "none"}
    assert daily_score([{"title": t} for t in labels], labels, {}) == 2
    assert daily_score([{"title": t} for t in "abde"], labels, {}) is None


def test_rows_align_signal_with_following_open():
    day, following = date(2026, 9, 10), date(2026, 9, 11)
    etf = [(datetime(d.year, d.month, d.day, 14, tzinfo=timezone.utc), o, c)
           for d, o, c in ((day, 100.0, 105.0), (following, 120.0, 90.0))]
    row = build_rows([day], {}, {}, {}, {"WTI": [], "USO": etf, "BNO": etf})[0]
    assert row["DESPUES USO mismo dia"] == pytest.approx(5)
    assert row["DESPUES USO a la apertura sig."] == pytest.approx(20)


def test_evaluate_detects_a_perfect_signal():
    assert "corr=+1.00" in evaluate([(float(x), float(x)) for x in range(-20, 21)])


def test_always_bullish_signal_in_a_rising_market_is_only_chance():
    moves = [1.0] * 70 + [-1.0] * 30
    assert "direccion=70% (azar 70" in evaluate([(1.0 + i / 100, r) for i, r in enumerate(moves)])


@pytest.mark.parametrize("title,is_report", [
    ("Oil rises 4% on Middle East worries", True),
    ("Brent tops $100 per barrel", True),
    ("Iran seizes oil tanker in Strait of Hormuz", False),
    ("OPEC+ agrees surprise output cut", False),
])
def test_price_report_split(title, is_report):
    assert bool(tells_price(title)) is is_report
