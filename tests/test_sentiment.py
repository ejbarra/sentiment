import json
import os
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from config import (
    OLLAMA_MODEL,
    OLLAMA_NUM_PREDICT,
    OLLAMA_TEMPERATURE,
    OLLAMA_TOP_P,
    SENTIMENT_VALUE_MAP,
    SUPPORTED_LANGUAGES,
    VALID_SENTIMENTS,
)
from feeds import RSS_FEEDS
from news_cache import NewsCache
from nodes.scorer import (
    build_payload,
    parse_response,
    score_article,
    score_node,
)
from nodes.dedup import dedup_node
from nodes.fetcher import _fetch_feed, _published_iso
from nodes.filter import filter_node, _score_article, _is_within_age_limit, detect_language
from nodes.aggregator import aggregate_node, _aggregate_to_signal


# ---------------------------------------------------------------------------
# Config / constants
# ---------------------------------------------------------------------------

class TestSentimentCategories:
    def test_valid_sentiments_count(self):
        assert len(VALID_SENTIMENTS) == 5

    def test_all_expected_labels(self):
        expected = {"bullish", "medium bullish", "neutral", "medium bearish", "bearish"}
        assert set(VALID_SENTIMENTS) == expected

    def test_value_map_covers_all(self):
        for label in VALID_SENTIMENTS:
            assert label in SENTIMENT_VALUE_MAP

    def test_value_map_ranges(self):
        assert SENTIMENT_VALUE_MAP["bullish"] == 2
        assert SENTIMENT_VALUE_MAP["medium bullish"] == 1
        assert SENTIMENT_VALUE_MAP["neutral"] == 0
        assert SENTIMENT_VALUE_MAP["medium bearish"] == -1
        assert SENTIMENT_VALUE_MAP["bearish"] == -2

    def test_value_map_symmetry(self):
        assert SENTIMENT_VALUE_MAP["bullish"] == -SENTIMENT_VALUE_MAP["bearish"]
        assert SENTIMENT_VALUE_MAP["medium bullish"] == -SENTIMENT_VALUE_MAP["medium bearish"]


class TestModelConfig:
    def test_temperature_is_zero(self):
        assert OLLAMA_TEMPERATURE == 0.0

    def test_top_p(self):
        assert OLLAMA_TOP_P == 0.9

    def test_num_predict(self):
        assert OLLAMA_NUM_PREDICT == 512

    def test_supported_languages(self):
        assert set(SUPPORTED_LANGUAGES) == {"en", "es"}


# ---------------------------------------------------------------------------
# parse_response
# ---------------------------------------------------------------------------

class TestParseResponse:
    def test_all_labels(self):
        for label in VALID_SENTIMENTS:
            content = json.dumps({"reason": "x", "sentiment": label})
            assert parse_response(content) == (label, "x", "")

    def test_no_channel_means_neutral(self):
        content = {"reason": "LNG, not crude", "sentiment": "medium bearish"}
        assert parse_response(json.dumps({**content, "channel": "none"}))[0] == "neutral"
        assert parse_response(json.dumps({**content, "channel": "supply"}))[0] == "medium bearish"

    @pytest.mark.parametrize("content", [
        "", None, "bullish", "{", "[]", '{"reason": "x"}',
        '{"sentiment": "very bullish"}', '{"sentiment": null}',
    ])
    def test_invalid_is_none_not_neutral(self, content):
        assert parse_response(content) is None


# ---------------------------------------------------------------------------
# build_payload
# ---------------------------------------------------------------------------

class TestBuildPayload:
    def test_structure(self):
        payload = build_payload("Oil rally", "Prices surge on OPEC cut")
        assert payload["model"] == OLLAMA_MODEL
        assert payload["stream"] is False
        assert payload["options"]["temperature"] == 0.0
        assert payload["options"]["num_predict"] == 512
        assert payload["options"]["top_p"] == 0.9

    def test_thinking_disabled(self):
        # qwen3.5 is a reasoning model: without this, it burns the whole
        # num_predict budget on <think> and never emits the label.
        payload = build_payload("Oil rally", "Prices surge on OPEC cut")
        assert payload["think"] is False

    def test_messages(self):
        payload = build_payload("Title", "Body")
        msgs = payload["messages"]
        assert len(msgs) == 2
        assert msgs[0]["role"] == "system"
        assert msgs[1]["role"] == "user"
        assert "Title" in msgs[1]["content"]
        assert "Body" in msgs[1]["content"]

    def test_truncates_body(self):
        long_body = "x" * 2000
        payload = build_payload("Title", long_body)
        user_content = payload["messages"][1]["content"]
        assert len(user_content) == 1500


# ---------------------------------------------------------------------------
# Impact level inference
# ---------------------------------------------------------------------------

class TestImpactLevel:
    def test_high_for_value_2(self):
        from nodes.scorer import _infer_impact_level
        assert _infer_impact_level(2) == "high"
        assert _infer_impact_level(-2) == "high"

    def test_medium_for_value_1(self):
        from nodes.scorer import _infer_impact_level
        assert _infer_impact_level(1) == "medium"
        assert _infer_impact_level(-1) == "medium"

    def test_low_for_value_0(self):
        from nodes.scorer import _infer_impact_level
        assert _infer_impact_level(0) == "low"


# ---------------------------------------------------------------------------
# NewsCache (deduplication)
# ---------------------------------------------------------------------------

class TestNewsCache:
    def setup_method(self):
        self._tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        self._tmp.close()
        self.cache = NewsCache(db_path=self._tmp.name)

    def teardown_method(self):
        self.cache.close()
        os.unlink(self._tmp.name)

    def test_store_and_get(self):
        self.cache.store("abc123", "Test Title", "Reuters", "bullish", 2)
        result = self.cache.get("abc123")
        assert result is not None
        assert result["sentiment"] == "bullish"
        assert result["sentiment_value"] == 2

    def test_is_duplicate_false_first(self):
        assert self.cache.is_duplicate("new_hash") is False

    def test_is_duplicate_true_after_store(self):
        self.cache.store("h1", "Title", "Source", "neutral", 0)
        assert self.cache.is_duplicate("h1") is True

    def test_compute_hash_deterministic(self):
        h1 = NewsCache.compute_hash("Title", "http://url.com")
        h2 = NewsCache.compute_hash("title", "http://url.com")
        assert h1 == h2

    def test_compute_hash_different_for_different_input(self):
        h1 = NewsCache.compute_hash("Title A", "http://a.com")
        h2 = NewsCache.compute_hash("Title B", "http://b.com")
        assert h1 != h2

    def test_clear(self):
        self.cache.store("h1", "T", "S", "bullish", 2)
        self.cache.store("h2", "T2", "S2", "bearish", -2)
        deleted = self.cache.clear()
        assert deleted == 2
        assert self.cache.is_duplicate("h1") is False

    def test_get_nonexistent(self):
        assert self.cache.get("nope") is None


# ---------------------------------------------------------------------------
# Filter: 24h time window
# ---------------------------------------------------------------------------

class TestFilterTimeWindow:
    def test_recent_article_passes(self):
        now = datetime.now(timezone.utc).isoformat()
        assert _is_within_age_limit(now, 24) is True

    def test_old_article_rejected(self):
        old = (datetime.now(timezone.utc) - timedelta(hours=25)).isoformat()
        assert _is_within_age_limit(old, 24) is False

    def test_boundary_24h_passes(self):
        boundary = (datetime.now(timezone.utc) - timedelta(hours=23, minutes=59)).isoformat()
        assert _is_within_age_limit(boundary, 24) is True

    def test_empty_date_passes(self):
        assert _is_within_age_limit("", 24) is True

    def test_unparseable_date_passes(self):
        assert _is_within_age_limit("not-a-date", 24) is True

    def test_rfc822_dates_are_filtered(self):
        # Formato normal de RSS; antes no se entendia y pasaban notas de meses atras.
        now = datetime.now(timezone.utc)
        fmt = "%a, %d %b %Y %H:%M:%S +0000"
        assert _is_within_age_limit((now - timedelta(hours=1)).strftime(fmt), 24) is True
        assert _is_within_age_limit((now - timedelta(days=90)).strftime(fmt), 24) is False

    def test_z_suffix_handled(self):
        now_z = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        assert _is_within_age_limit(now_z, 24) is True


# ---------------------------------------------------------------------------
# Language detection
# ---------------------------------------------------------------------------

class TestLanguageDetection:
    def test_detect_english(self):
        lang = detect_language("OPEC announces production cut amid rising demand")
        assert lang == "en"

    def test_detect_spanish(self):
        lang = detect_language("La OPEP anuncia recorte de produccion ante la creciente demanda")
        assert lang == "es"

    def test_english_short_text(self):
        lang = detect_language("Oil prices surge on supply fears")
        assert lang == "en"

    def test_spanish_short_text(self):
        lang = detect_language("Los precios del petroleo suben por temores de suministro")
        assert lang == "es"

    def test_spanish_headline_misread_as_catalan(self):
        assert detect_language("El petróleo cayó cerca del 3 % después de que Trump descartara un ataque inmediato") == "es"

    def test_filter_node_discards_non_en_es(self):
        state = {
            "raw_articles": [
                {
                    "title": "OPEC anuncia recorte",
                    "summary": "La OPEP reduce produccion significativamente",
                    "url": "http://test.com/1",
                    "source": "Test ES",
                    "published": datetime.now(timezone.utc).isoformat(),
                    "relevance_score": 0.0,
                    "matched_categories": [],
                    "llm_summary": "",
                    "article_hash": "",
                    "sentiment": "",
                    "sentiment_score": 0.0,
                    "sentiment_value": 0,
                    "impact_level": "",
                    "impact_reason": "",
                    "idioma_detectado": "",
                    "feed_origen": "Test ES",
                },
                {
                    "title": "OPEC announces significant production cut",
                    "summary": "OPEC reduces production significantly amid demand concerns",
                    "url": "http://test.com/2",
                    "source": "Test EN",
                    "published": datetime.now(timezone.utc).isoformat(),
                    "relevance_score": 0.0,
                    "matched_categories": [],
                    "llm_summary": "",
                    "article_hash": "",
                    "sentiment": "",
                    "sentiment_score": 0.0,
                    "sentiment_value": 0,
                    "impact_level": "",
                    "impact_reason": "",
                    "idioma_detectado": "",
                    "feed_origen": "Test EN",
                },
            ],
            "filtered_articles": [],
            "discarded_count": 0,
            "expired_count": 0,
            "language_discarded_count": 0,
        }
        result = filter_node(state)
        for a in result["filtered_articles"]:
            assert a["idioma_detectado"] in SUPPORTED_LANGUAGES
        assert result["language_discarded_count"] >= 0


# ---------------------------------------------------------------------------
# Feeds validation
# ---------------------------------------------------------------------------

class TestFeedsConfig:
    def test_all_feeds_have_name_and_url(self):
        for feed in RSS_FEEDS:
            assert feed["name"]
            assert feed["url"].startswith("https://")

    def test_names_are_unique(self):
        names = [f["name"] for f in RSS_FEEDS]
        assert len(names) == len(set(names))


class TestFetcher:
    def test_date_from_url_when_feed_has_none(self):
        entry = {"link": "https://www.worldoil.com/news/2026/7/3/some-title/"}
        assert _published_iso(entry).startswith("2026-07-04T00:00")

    def test_no_date_anywhere(self):
        assert _published_iso({"link": "https://x.com/a"}) == ""

    @patch("nodes.fetcher.requests.get")
    def test_newest_entries_win_the_cap(self, mock_get):
        items = "".join(
            f"<item><title>day {d}</title><link>https://x.com/{d}</link>"
            f"<pubDate>{d:02d} Jul 2026 10:00:00 GMT</pubDate></item>"
            for d in (1, 9, 3, 8, 2, 7, 6)
        )
        mock_get.return_value.content = f"<rss version='2.0'><channel>{items}</channel></rss>".encode()
        titles = [a["title"] for a in _fetch_feed({"name": "T", "url": "https://x.com"})]
        assert titles == ["day 9", "day 8", "day 7", "day 6", "day 3"]


class TestRelevance:
    @pytest.mark.parametrize("title", [
        "Oil Hits One-Month High", "Ukraine Hits Russian Refineries",
        "Two tankers struck", "El crudo sube con fuerza", "La OPEP recorta",
    ])
    def test_oil_titles_pass(self, title):
        assert _score_article(title)[0] == 1.0

    @pytest.mark.parametrize("title", ["Turmoil in parliament", "Actor wins award"])
    def test_unrelated_titles_fail(self, title):
        assert _score_article(title)[0] == 0.0


class TestDedup:
    @patch("nodes.dedup.NewsCache")
    def test_cached_and_repeated_stories_are_dropped(self, mock_cache_cls):
        mock_cache_cls.compute_hash.side_effect = lambda title, url: url
        mock_cache_cls.return_value.is_duplicate.side_effect = lambda h: h == "seen"
        articles = [
            {"title": "Already analyzed story", "url": "seen", "source": "Rigzone"},
            {"title": "Oil Hits One-Month High", "url": "a", "source": "OilPrice.com"},
            {"title": "Oil hits one-month high - Reuters", "url": "b", "source": "GNews WTI Brent"},
            {"title": "Oil falls to one-year low", "url": "c", "source": "Rigzone"},
        ]
        result = dedup_node({"filtered_articles": articles})
        assert [a["url"] for a in result["filtered_articles"]] == ["a", "c"]
        assert result["duplicate_count"] == 2


# ---------------------------------------------------------------------------
# Aggregator: 5-category signal mapping
# ---------------------------------------------------------------------------

class TestAggregator:
    def test_signal_mapping_bullish(self):
        assert _aggregate_to_signal(1.8) == "bullish"

    def test_signal_mapping_medium_bullish(self):
        assert _aggregate_to_signal(0.8) == "medium bullish"

    def test_signal_mapping_neutral(self):
        assert _aggregate_to_signal(0.2) == "neutral"

    def test_signal_mapping_medium_bearish(self):
        assert _aggregate_to_signal(-0.8) == "medium bearish"

    def test_signal_mapping_bearish(self):
        assert _aggregate_to_signal(-1.8) == "bearish"

    def test_aggregate_empty_articles(self):
        state = {
            "scored_articles": [],
            "aggregate_signal": "",
            "aggregate_score": 0.0,
            "top_drivers": [],
        }
        result = aggregate_node(state)
        assert result["aggregate_signal"] == "no data"
        assert result["aggregate_score"] == 0.0

    def test_aggregate_single_bullish(self):
        state = {
            "scored_articles": [
                {
                    "title": "OPEC cuts production",
                    "source": "Reuters",
                    "sentiment": "bullish",
                    "sentiment_score": 2.0,
                    "sentiment_value": 2,
                    "impact_level": "high",
                }
            ],
            "aggregate_signal": "",
            "aggregate_score": 0.0,
            "top_drivers": [],
        }
        result = aggregate_node(state)
        assert result["aggregate_signal"] == "bullish"
        assert result["aggregate_score"] == 2.0

    def test_aggregate_mixed_articles(self):
        state = {
            "scored_articles": [
                {
                    "title": "Oil rally",
                    "source": "Reuters",
                    "sentiment": "bullish",
                    "sentiment_score": 2.0,
                    "sentiment_value": 2,
                    "impact_level": "high",
                },
                {
                    "title": "Demand drops",
                    "source": "Bloomberg",
                    "sentiment": "bearish",
                    "sentiment_score": -2.0,
                    "sentiment_value": -2,
                    "impact_level": "high",
                },
            ],
            "aggregate_signal": "",
            "aggregate_score": 0.0,
            "top_drivers": [],
        }
        result = aggregate_node(state)
        assert result["aggregate_signal"] == "neutral"
        assert abs(result["aggregate_score"]) < 0.1


# ---------------------------------------------------------------------------
# score_article: direct Ollama integration tests
# ---------------------------------------------------------------------------

def _mock_response(label: str) -> MagicMock:
    mock_resp = MagicMock()
    mock_resp.json.return_value = {
        "message": {"content": json.dumps({"reason": "why", "sentiment": label}) if label else ""},
    }
    return mock_resp


@patch("nodes.scorer.requests.post")
class TestScoreArticle:
    def test_valid_label(self, mock_post):
        mock_post.return_value = _mock_response("bullish")
        result = score_article("OPEC cuts", "Production reduced")
        assert (result["label"], result["reason"], result["retry_used"]) == ("bullish", "why", False)

    def test_empty_triggers_retry(self, mock_post):
        mock_post.side_effect = [_mock_response(""), _mock_response("medium bearish")]
        result = score_article("Oil drops", "Prices fall")
        assert (result["label"], result["retry_used"]) == ("medium bearish", True)

    def test_two_failures_give_no_label(self, mock_post):
        mock_post.side_effect = [_mock_response(""), _mock_response("")]
        assert score_article("Mystery news", "Unclear impact")["label"] is None

    def test_request_errors_give_no_label(self, mock_post):
        import requests as req_lib
        mock_post.side_effect = req_lib.exceptions.Timeout()
        result = score_article("Slow news", "Takes too long")
        assert result["label"] is None
        assert "Timeout" in result["error"]


# ---------------------------------------------------------------------------
# score_node
# ---------------------------------------------------------------------------

def _article(title: str) -> dict:
    return {
        "title": title, "summary": "OPEC cut production", "source": "Test",
        "article_hash": f"hash {title}", "idioma_detectado": "es",
    }


@patch("nodes.scorer.NewsCache")
@patch("nodes.scorer.score_article")
class TestScoreNode:
    def _result(self, label):
        return {"label": label, "reason": "why", "channel": "supply", "latency_ms": 1.0, "retry_used": False, "error": "e"}

    def test_all_five_categories(self, mock_score, mock_cache_cls):
        for label in VALID_SENTIMENTS:
            mock_score.return_value = self._result(label)
            art = score_node({"filtered_articles": [_article("x")]})["scored_articles"][0]
            assert art["sentiment"] == label
            assert art["sentiment_value"] == SENTIMENT_VALUE_MAP[label]
            assert art["impact_reason"] == "why"
            assert art["idioma_detectado"] == "es"

    def test_failures_are_excluded_and_not_cached(self, mock_score, mock_cache_cls):
        # Regresion oct-2026: el modelo no estaba instalado y todo salia "neutral".
        mock_score.side_effect = [self._result(None), self._result("bearish")]
        result = score_node({"filtered_articles": [_article("a"), _article("b")]})
        assert [a["title"] for a in result["scored_articles"]] == ["b"]
        assert result["failed_count"] == 1
        assert mock_cache_cls.return_value.store.call_count == 1


class TestRunHistory:
    def test_old_database_gets_new_columns(self, tmp_path):
        import sqlite3
        db = tmp_path / "old.db"
        conn = sqlite3.connect(db)
        conn.execute(
            "CREATE TABLE run_history (id INTEGER PRIMARY KEY, run_timestamp TEXT, "
            "aggregate_signal TEXT, aggregate_score REAL, raw_articles INTEGER, "
            "analyzed_articles INTEGER, discarded_count INTEGER, duplicate_count INTEGER, "
            "expired_count INTEGER, language_discarded_count INTEGER, "
            "sentiment_breakdown TEXT, top_drivers TEXT)"
        )
        conn.execute("INSERT INTO run_history (id, run_timestamp) VALUES (1, 'old')")
        conn.commit()
        conn.close()

        for _ in range(2):  # la migracion debe poder repetirse
            cache = NewsCache(db)
            cache.close()
        cache = NewsCache(db)
        cache.record_run("new", "bullish", 1.0, 1, 1, 0, 0, 0, 0, {}, [], "m", 2, "neutral", 0.1, 9, 7)
        cache.close()
        rows = sqlite3.connect(db).execute(
            "SELECT run_timestamp, model, failed_count, signal_24h, articles_24h FROM run_history ORDER BY id"
        ).fetchall()
        assert rows == [("old", None, None, None, None), ("new", "m", 2, "neutral", 9)]


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
