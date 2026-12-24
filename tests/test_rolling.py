from datetime import datetime, timedelta, timezone
from itertools import count
from unittest.mock import patch

import pytest

from config import ROLLING_HALF_LIFE_HOURS
from main import print_report
from news_cache import NewsCache
from nodes.aggregator import aggregate_node, rolling_signal
from nodes.dedup import dedup_node

NOW = datetime.now(timezone.utc)
IDS = count()
LABELS = {2: "bullish", 1: "medium bullish", 0: "neutral", -1: "medium bearish", -2: "bearish"}


def article(value, age=0.0, title="x", event=None):
    return {"article_hash": str(next(IDS)), "event_id": event, "title": title, "source": "s",
            "sentiment": LABELS[value], "sentiment_value": value, "age_hours": age}


@pytest.fixture
def cache(tmp_path):
    cache = NewsCache(tmp_path / "news.db")
    yield cache
    cache.close()


def store(cache, title, value, hours_ago=None, source="s"):
    published = (NOW - timedelta(hours=hours_ago)).isoformat() if hours_ago is not None else ""
    cache.store(title, title, source, LABELS[value], value, published)


def test_equal_ages_match_the_per_run_formula():
    values = [2, -1, 0, -2, 1]
    scored = [{"title": "x", "source": "s", "sentiment": LABELS[v], "sentiment_score": float(v),
               "impact_level": {2: "high", 1: "medium", 0: "low"}[abs(v)]} for v in values]
    per_run = aggregate_node({"scored_articles": scored})["aggregate_score"]
    assert rolling_signal([article(v, age=5) for v in values])["score"] == pytest.approx(per_run)


def test_older_news_weighs_half_after_one_half_life():
    result = rolling_signal([article(2), article(-2, age=ROLLING_HALF_LIFE_HOURS)])
    assert result["score"] == pytest.approx((2 - 2 * 0.5) / 1.5, abs=1e-3)


def test_no_articles_is_no_data():
    assert rolling_signal([])["signal"] == "no data"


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


def test_report_shows_the_24h_signal_when_the_run_has_nothing_new(capsys):
    print_report({"rolling": rolling_signal([article(-2)] * 3)})
    out = capsys.readouterr().out
    assert "This run only     : NO DATA" in out
    assert "SIGNAL, LAST 24 H    : BEARISH" in out
    assert "few events" in out
