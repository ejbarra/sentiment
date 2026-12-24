from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pytest
import requests

from news_cache import NewsCache
from nodes.aggregator import rolling_signal
from nodes.grouper import assign_events, group_node

# Vectores de juguete: mismo eje = mismo tema (similitud 1), ejes distintos = 0.
TOPIC = {"tanker": [1.0, 0.0], "opec": [0.0, 1.0]}


def fake_embed(texts):
    return [TOPIC[t.split()[0]] for t in texts]


def article(title, value=2, age=1.0, event=None):
    return {"article_hash": title, "event_id": event, "title": title, "source": "s",
            "sentiment": "bullish", "sentiment_value": value, "channel": "supply", "age_hours": age}


@pytest.fixture
def judge():
    with patch("nodes.grouper.embed", side_effect=fake_embed), \
         patch("nodes.grouper.same_event", return_value=True) as mock:
        yield mock


def test_same_event_joins_the_oldest_article(judge):
    events = assign_events([article("tanker b", age=1), article("tanker a", age=5), article("opec x")])
    assert events == {"tanker a": "tanker a", "tanker b": "tanker a", "opec x": "opec x"}


def test_similar_text_is_not_enough(judge):
    judge.return_value = False
    events = assign_events([article("tanker a"), article("tanker b")])
    assert len(set(events.values())) == 2


def test_different_topics_are_not_even_asked(judge):
    assign_events([article("tanker a"), article("opec x")])
    judge.assert_not_called()


def test_opposite_directions_never_join(judge):
    events = assign_events([article("tanker conflict", 2), article("tanker peace", -2)])
    assert len(set(events.values())) == 2
    judge.assert_not_called()


def test_no_chaining_through_intermediate_articles(judge):
    # b es igual a "a" y "c" es igual a b, pero "c" no lo es a "a": c queda aparte.
    judge.side_effect = lambda leader, new: (leader, new) != ("tanker a", "tanker c")
    events = assign_events([article("tanker a", age=3), article("tanker b", age=2), article("tanker c", age=1)])
    assert events == {"tanker a": "tanker a", "tanker b": "tanker a", "tanker c": "tanker c"}


def test_new_article_joins_an_event_from_a_previous_run(judge):
    events = assign_events([article("tanker old", age=9, event="E1"), article("tanker new")])
    assert events == {"tanker new": "E1"}


def test_an_event_counts_once_however_many_articles_it_has():
    repeated = [article(f"t{i}", 2, event="E") for i in range(6)]
    result = rolling_signal(repeated + [article("other", -2)])
    assert result["score"] == 0.0
    assert (result["events"], result["articles"]) == (2, 7)
    assert "+5 more" in result["drivers"][0]


def test_failure_leaves_articles_ungrouped_and_the_next_run_retries(tmp_path):
    db = tmp_path / "news.db"
    cache = NewsCache(db)
    now = datetime.now(timezone.utc)
    for i, title in enumerate(("tanker a", "tanker b")):
        cache.store(title, title, "s", "bullish", 2, (now - timedelta(hours=2 - i)).isoformat())
    cache.close()

    def event_ids():
        cache = NewsCache(db)
        found = {a["article_hash"]: a["event_id"] for a in cache.recent(datetime.now(timezone.utc), 24)}
        cache.close()
        return found

    with patch("nodes.grouper.NewsCache", side_effect=lambda: NewsCache(db)):
        with patch("nodes.grouper.requests.post", side_effect=requests.exceptions.ConnectionError()):
            group_node({})
        assert event_ids() == {"tanker a": None, "tanker b": None}
        with patch("nodes.grouper.embed", side_effect=fake_embed), \
             patch("nodes.grouper.same_event", return_value=True):
            group_node({})
        assert event_ids() == {"tanker a": "tanker a", "tanker b": "tanker a"}
