import json
from unittest.mock import patch

import pytest
import requests

from config import UNCLEAR
from nodes.aggregator import split_signals
from nodes.scorer import score_article
from nodes.sign_check import sign_is_doubtful


def answers(*contents):
    """Respuestas sucesivas del modelo."""
    def response(content):
        class Response:
            raise_for_status = staticmethod(lambda: None)
            json = staticmethod(lambda: {"message": {"content": json.dumps(content)}})
        return Response
    return patch("requests.post", side_effect=[response(c) for c in contents])


@pytest.mark.parametrize("title, value, channel, answer, doubtful", [
    ("Hormuz reopens", 1, "supply", {"crude_available": "more"}, True),
    ("Hormuz reopens", -1, "supply", {"crude_available": "more"}, False),
    ("Hormuz reopens", 1, "supply", {"crude_available": "same"}, False),
    ("Oil crashes 3% as strike ruled out", 1, "supply", {"price": "down"}, True),
    ("Oil crashes 3% as strike ruled out", -2, "supply", {"price": "down"}, False),
])
def test_doubtful_only_when_the_answers_are_opposite(title, value, channel, answer, doubtful):
    with answers(answer):
        assert sign_is_doubtful(title, value, channel) is doubtful


@pytest.mark.parametrize("value, channel", [(0, "supply"), (1, "demand"), (0, "none")])
def test_neutral_and_demand_news_are_not_checked(value, channel):
    with patch("requests.post") as post:
        assert sign_is_doubtful("China imports more coal", value, channel) is False
    post.assert_not_called()


def test_a_failed_check_keeps_the_classification():
    with patch("requests.post", side_effect=requests.exceptions.Timeout()):
        assert sign_is_doubtful("Hormuz reopens", 1, "supply") is False


def test_doubtful_news_does_not_vote():
    with answers({"reason": "less risk", "channel": "supply", "sentiment": "bullish"}, {"crude_available": "more"}):
        result = score_article("Hormuz reopens", "")
    assert (result["label"], result["channel"]) == ("neutral", UNCLEAR)
    assert "bullish" in result["reason"]
    article = {"article_hash": "a", "event_id": None, "title": "Hormuz reopens", "source": "s",
               "sentiment": "neutral", "sentiment_value": 0, "channel": UNCLEAR, "age_hours": 1}
    signals = split_signals([article])
    assert signals["facts"]["signal"] == "no data" and signals["unclear"] == 1
