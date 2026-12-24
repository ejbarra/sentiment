from datetime import datetime, timedelta, timezone
from itertools import count
from unittest.mock import patch

import pytest

from config import ROLLING_HALF_LIFE_HOURS
from main import print_report
from news_cache import NewsCache
from nodes.aggregator import rolling_signal, split_signals
from nodes.dedup import dedup_node
from nodes.price_news import tells_price

NOW = datetime.now(timezone.utc)
IDS = count()
LABELS = {2: "bullish", 1: "medium bullish", 0: "neutral", -1: "medium bearish", -2: "bearish"}


def article(value, age=0.0, title="x", event=None, channel="supply"):
    return {"article_hash": str(next(IDS)), "event_id": event, "title": title, "source": "s",
            "sentiment": LABELS[value], "sentiment_value": value, "channel": channel, "age_hours": age}


@pytest.fixture
def cache(tmp_path):
    cache = NewsCache(tmp_path / "news.db")
    yield cache
    cache.close()


def store(cache, title, value, hours_ago=None, source="s"):
    published = (NOW - timedelta(hours=hours_ago)).isoformat() if hours_ago is not None else ""
    cache.store(title, title, source, LABELS[value], value, published)


def test_stronger_news_weighs_more():
    # pesos 1.5, 1, 0.5, 1.5, 1
    result = rolling_signal([article(v, age=5) for v in (2, -1, 0, -2, 1)])
    assert result["score"] == 0
    assert rolling_signal([article(2), article(0)])["score"] == 1.5


def test_older_news_weighs_half_after_one_half_life():
    result = rolling_signal([article(2), article(-2, age=ROLLING_HALF_LIFE_HOURS)])
    assert result["score"] == pytest.approx((2 - 2 * 0.5) / 1.5, abs=1e-3)


def test_no_articles_is_no_data():
    assert rolling_signal([])["signal"] == "no data"


def test_news_without_effect_on_crude_does_not_dilute_the_signal():
    signals = split_signals([article(-2)] * 2 + [article(0, channel="none")] * 20)
    assert (signals["facts"]["score"], signals["facts"]["articles"], signals["no_effect"]) == (-2.0, 2, 20)
    assert split_signals([article(0, channel="none")])["facts"]["signal"] == "no data"


def test_facts_and_price_are_separate():
    signals = split_signals([article(2, title="Tanker hit off Oman"),
                             article(-2, title="Oil falls as Trump rules out strike"),  # el modelo dijo "supply"
                             article(-2, title="Cierre de la mezcla mexicana", channel="price report")])
    assert (signals["facts"]["score"], signals["facts"]["articles"]) == (2, 1)
    assert (signals["price"]["score"], signals["price"]["articles"]) == (-2, 2)


@pytest.mark.parametrize("title, expected", [
    ("Brent slips below $90 - Reuters", True), ("WTI near $80", True),
    ("Trump eases Iran tensions, sending oil prices down 3%", True),
    ("El precio del petróleo baja un 1,22%", True), ("El Brent cae un 3%", True),
    ("Oil down on Strait of Hormuz traffic talks", True),
    ("WTI Crude Stocks Rise 800,000 Barrels", False), ("U.S. crude oil exports surge to record", False),
    ("Russian oil output edges down 0.7%", False), ("Oil tanker hit in Hormuz", False),
    ("Houthis attack two Saudi refineries", False), ("OPEC+ to raise oil output in September", False),
])
def test_price_headlines(title, expected):
    assert tells_price(title) is expected


def test_channel_survives_the_cache(cache):
    cache.store("h", "t", "s", "neutral", 0, NOW.isoformat(), "none")
    assert cache.recent(NOW, 24)[0]["channel"] == "none"


def test_drivers_skip_neutral_and_prefer_recent():
    drivers = rolling_signal([article(-2, 20, "old"), article(0, 0, "flat"), article(2, 1, "new")])["drivers"]
    assert len(drivers) == 2
    assert "new" in drivers[0] and "1h ago" in drivers[0]


def test_window_uses_publication_time_not_analysis_time(cache):
    store(cache, "fresh", 2, hours_ago=3)
    store(cache, "published long ago, analyzed now", -2, hours_ago=30)
    store(cache, "no date", 1)
    recent = {a["title"]: a["age_hours"] for a in cache.recent(NOW, 24)}
    assert recent.keys() == {"fresh", "no date"}
    assert recent["fresh"] == pytest.approx(3, abs=0.01)


def test_one_new_article_does_not_decide_the_signal(cache):
    for i in range(9):
        store(cache, f"earlier run {i}", -2, hours_ago=6)
    store(cache, "single new article", 2, hours_ago=0)
    result = rolling_signal(cache.recent(NOW, 24))
    assert result["articles"] == 10
    assert result["signal"] == "medium bearish"


def test_same_headline_from_a_previous_run_is_not_counted_twice(cache, tmp_path):
    store(cache, "Oil Hits One-Month High", 2, hours_ago=2, source="OilPrice.com")
    store(cache, "Tankers struck off Oman coast", 2, hours_ago=40, source="Rigzone")
    articles = [
        {"title": "Oil hits one-month high - Reuters", "url": "a", "source": "GNews WTI Brent"},
        {"title": "Tankers struck off Oman coast", "url": "b", "source": "CNBC"},  # la otra ya vencio
    ]
    with patch("nodes.dedup.NewsCache", wraps=NewsCache) as mocked:
        mocked.side_effect = lambda: NewsCache(tmp_path / "news.db")
        mocked.compute_hash = NewsCache.compute_hash
        result = dedup_node({"filtered_articles": articles})
    assert [a["url"] for a in result["filtered_articles"]] == ["b"]


def test_report_shows_both_readings_when_the_run_has_nothing_new(capsys):
    news = [article(2)] * 3 + [article(-2, title="Oil falls 3%")] * 3
    price = {"wti": 80.93, "date": "2026-12-24", "change_1d_pct": -1.1, "change_5d_pct": -0.4}
    print_report({"signals": split_signals(news), "market_price": price})
    out = capsys.readouterr().out
    assert "no new articles since the last run" in out
    assert "SUPPLY AND DEMAND, LAST 24 H : BULLISH" in out and "few events" in out
    assert "WTI $80.93" in out and "3 price headlines: BEARISH" in out
    assert "opposite directions" in out


def test_report_from_an_older_version_does_not_crash(capsys):
    print_report({"rolling": {"signal": "neutral"}})
    assert "older version" in capsys.readouterr().out
    signals = split_signals([article(2)])
    del signals["unclear"], signals["no_effect"]
    print_report({"signals": signals})
    assert "Not counted" not in capsys.readouterr().out
