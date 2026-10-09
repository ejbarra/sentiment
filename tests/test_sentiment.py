import json
import os
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

import pytest

sys.path.insert(0, os.path.dirname(__file__))

from config import (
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
    clean_label,
    extract_response,
    parse_done_reason,
    score_article,
    score_node,
    NUM_PREDICT,
    VALID_LABELS,
    TIMEOUT_SECONDS,
)
from nodes.filter import filter_node, _is_within_age_limit, detect_language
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

    def test_valid_labels_matches_config(self):
        assert VALID_LABELS == set(VALID_SENTIMENTS)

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

    def test_num_predict_matches_scorer(self):
        assert OLLAMA_NUM_PREDICT == NUM_PREDICT

    def test_timeout(self):
        assert TIMEOUT_SECONDS == 60

    def test_supported_languages(self):
        assert set(SUPPORTED_LANGUAGES) == {"en", "es"}


# ---------------------------------------------------------------------------
# clean_label (robust parsing)
# ---------------------------------------------------------------------------

class TestCleanLabel:
    def test_exact_match_all_labels(self):
        for label in VALID_LABELS:
            assert clean_label(label) == label

    def test_strips_whitespace(self):
        assert clean_label("  bullish  ") == "bullish"

    def test_strips_newlines(self):
        assert clean_label("medium bearish\n") == "medium bearish"

    def test_strips_punctuation(self):
        assert clean_label("bullish.") == "bullish"
        assert clean_label('"neutral"') == "neutral"

    def test_case_insensitive(self):
        assert clean_label("BULLISH") == "bullish"
        assert clean_label("Medium Bearish") == "medium bearish"

    def test_embedded_label_extracted(self):
        assert clean_label("The sentiment is bullish today") == "bullish"
        assert clean_label("Classification: medium bullish") == "medium bullish"

    def test_empty_returns_empty(self):
        assert clean_label("") == ""

    def test_none_returns_empty(self):
        assert clean_label(None) == ""

    def test_json_wrapped_response(self):
        assert clean_label('{"label": "bearish"}') == "bearish"

    def test_long_paragraph_with_label(self):
        text = (
            "After analyzing the oil market data and geopolitical factors, "
            "my classification is medium bullish based on the moderate supply "
            "constraints and seasonal demand patterns."
        )
        assert clean_label(text) == "medium bullish"

    def test_think_tokens_stripped(self):
        raw = "<think>OPEC cuts are bullish</think>\nbullish"
        assert clean_label(raw) == "bullish"

    def test_thinking_tags_stripped(self):
        raw = "<thinking>Analyzing...</thinking>\nbearish"
        assert clean_label(raw) == "bearish"

    def test_special_tokens_stripped(self):
        raw = "</think>The answer is medium bullish"
        assert clean_label(raw) == "medium bullish"

    def test_multiline_think(self):
        raw = "<think>\nLine 1\nLine 2\n</think>\nmedium bullish"
        assert clean_label(raw) == "medium bullish"

    def test_empty_after_strip(self):
        assert clean_label("<think>reasoning</think>") == ""

    def test_garbage_returns_empty(self):
        assert clean_label("I don't know what to say") == ""
        assert clean_label("???") == ""


# ---------------------------------------------------------------------------
# build_payload
# ---------------------------------------------------------------------------

class TestBuildPayload:
    def test_structure(self):
        payload = build_payload("Oil rally", "Prices surge on OPEC cut")
        assert payload["model"] == "qwen3.5:9b"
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
        # The news_text is truncated to 1000 chars, then wrapped with the classify prompt
        prefix = "Classify the sentiment of this oil news.\n\n"
        assert len(user_content) <= 1000 + len(prefix) + 50  # small margin for "Title: Title\nContent: "


# ---------------------------------------------------------------------------
# extract_response / parse_done_reason
# ---------------------------------------------------------------------------

class TestExtractResponse:
    def test_normal(self):
        data = {"message": {"content": "bullish"}}
        assert extract_response(data) == "bullish"

    def test_none_content(self):
        data = {"message": {"content": None}}
        assert extract_response(data) == ""

    def test_missing_message(self):
        assert extract_response({}) == ""


class TestParseDoneReason:
    def test_normal(self):
        assert parse_done_reason({"done_reason": "stop"}) == "stop"

    def test_missing(self):
        assert parse_done_reason({}) == "unknown"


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
    def test_no_removed_feeds(self):
        removed_names = {
            "Reuters Energy", "Bloomberg Markets", "Financial Times",
            "Energy Intelligence", "S&P Global Platts", "RT News",
            "Natural Gas Intel",
        }
        feed_names = {f["name"] for f in RSS_FEEDS}
        assert feed_names.isdisjoint(removed_names)

    def test_retained_feeds_present(self):
        retained = {"OilPrice.com", "Rigzone", "EIA News", "Investing.com Oil",
                     "MarketWatch", "Seeking Alpha Energy", "Al Jazeera", "Middle East Eye"}
        feed_names = {f["name"] for f in RSS_FEEDS}
        assert retained.issubset(feed_names)

    def test_new_english_feeds_present(self):
        new_en = {"World Oil", "Oil & Gas Journal", "Upstream Online",
                   "Hellenic Shipping Oil", "Argus Media", "API News",
                   "Offshore Engineer", "Hart Energy", "CNBC Energy", "Reuters Oil Report"}
        feed_names = {f["name"] for f in RSS_FEEDS}
        assert new_en.issubset(feed_names)

    def test_new_spanish_feeds_present(self):
        new_es = {"El Economista Energia", "Expansion Energia",
                   "Cinco Dias Energia", "Bolsamania Petroleo"}
        feed_names = {f["name"] for f in RSS_FEEDS}
        assert new_es.issubset(feed_names)

    def test_arab_news_present(self):
        feed_names = {f["name"] for f in RSS_FEEDS}
        assert "Arab News Energy" in feed_names

    def test_all_feeds_have_name_and_url(self):
        for feed in RSS_FEEDS:
            assert "name" in feed and feed["name"]
            assert "url" in feed and feed["url"]

    def test_total_feed_count(self):
        assert len(RSS_FEEDS) >= 23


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
        assert result["aggregate_signal"] == "neutral"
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

def _mock_response(content: str, done_reason: str = "stop") -> MagicMock:
    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.raise_for_status = MagicMock()
    mock_resp.json.return_value = {
        "message": {"content": content},
        "done_reason": done_reason,
    }
    return mock_resp


class TestScoreArticle:
    @patch("nodes.scorer.requests.post")
    def test_valid_label(self, mock_post):
        mock_post.return_value = _mock_response("bullish")
        result = score_article("OPEC cuts", "Production reduced")
        assert result["label"] == "bullish"
        assert result["retry_used"] is False
        assert result["latency_ms"] > 0

    @patch("nodes.scorer.requests.post")
    def test_empty_triggers_retry(self, mock_post):
        mock_post.side_effect = [
            _mock_response("", done_reason="length"),
            _mock_response("medium bearish"),
        ]
        result = score_article("Oil drops", "Prices fall")
        assert result["label"] == "medium bearish"
        assert result["retry_used"] is True
        assert mock_post.call_count == 2

    @patch("nodes.scorer.requests.post")
    def test_both_empty_falls_neutral(self, mock_post):
        mock_post.side_effect = [
            _mock_response("", done_reason="length"),
            _mock_response("", done_reason="length"),
        ]
        result = score_article("Mystery news", "Unclear impact")
        assert result["label"] == "neutral"
        assert result["retry_used"] is True

    @patch("nodes.scorer.requests.post")
    def test_timeout_returns_neutral(self, mock_post):
        import requests as req_lib
        mock_post.side_effect = req_lib.exceptions.Timeout()
        result = score_article("Slow news", "Takes too long")
        assert result["label"] == "neutral"
        assert result["done_reason"] == "timeout_attempt1"

    @patch("nodes.scorer.requests.post")
    def test_think_tokens_cleaned(self, mock_post):
        mock_post.return_value = _mock_response("<think>reasoning...</think>\nbearish")
        result = score_article("Bearish news", "Market crash")
        assert result["label"] == "bearish"


# ---------------------------------------------------------------------------
# score_node: integration with cache + 5 categories
# ---------------------------------------------------------------------------

class TestScoreNode:
    def _make_article(self, title="Oil prices surge", url="http://test.com/1"):
        return {
            "title": title,
            "summary": "OPEC cut production",
            "url": url,
            "source": "Test",
            "published": datetime.now(timezone.utc).isoformat(),
            "relevance_score": 0.8,
            "matched_categories": ["OIL_DIRECT:crude oil"],
            "llm_summary": "OPEC production cut announced",
            "article_hash": "",
            "sentiment": "",
            "sentiment_score": 0.0,
            "sentiment_value": 0,
            "impact_level": "",
            "impact_reason": "",
            "idioma_detectado": "en",
            "feed_origen": "Test",
        }

    @patch("nodes.scorer.NewsCache")
    @patch("nodes.scorer.score_article")
    def test_valid_response_mapped(self, mock_score, mock_cache_cls):
        mock_score.return_value = {
            "label": "medium bullish", "latency_ms": 5000.0,
            "raw_response": "medium bullish", "done_reason": "stop",
            "retry_used": False,
        }
        mock_cache_cls.compute_hash.return_value = "hash_mb"
        mock_cache_cls.return_value.is_duplicate.return_value = False
        state = {
            "filtered_articles": [self._make_article()],
            "scored_articles": [],
            "duplicate_count": 0,
        }
        result = score_node(state)
        assert len(result["scored_articles"]) == 1
        art = result["scored_articles"][0]
        assert art["sentiment"] == "medium bullish"
        assert art["sentiment_value"] == 1
        assert art["sentiment_score"] == 1.0

    @patch("nodes.scorer.NewsCache")
    @patch("nodes.scorer.score_article")
    def test_empty_response_falls_neutral(self, mock_score, mock_cache_cls):
        mock_score.return_value = {
            "label": "neutral", "latency_ms": 3000.0,
            "raw_response": "", "done_reason": "length",
            "retry_used": True,
        }
        mock_cache_cls.compute_hash.return_value = "hash_inv"
        mock_cache_cls.return_value.is_duplicate.return_value = False
        state = {
            "filtered_articles": [self._make_article()],
            "scored_articles": [],
            "duplicate_count": 0,
        }
        result = score_node(state)
        assert len(result["scored_articles"]) == 1
        art = result["scored_articles"][0]
        assert art["sentiment"] == "neutral"
        assert art["sentiment_value"] == 0

    @patch("nodes.scorer.NewsCache")
    @patch("nodes.scorer.score_article")
    def test_timeout_returns_neutral(self, mock_score, mock_cache_cls):
        mock_score.return_value = {
            "label": "neutral", "latency_ms": 60000.0,
            "raw_response": "", "done_reason": "timeout_attempt1",
            "retry_used": False,
        }
        mock_cache_cls.compute_hash.return_value = "hash_exc"
        mock_cache_cls.return_value.is_duplicate.return_value = False
        state = {
            "filtered_articles": [self._make_article()],
            "scored_articles": [],
            "duplicate_count": 0,
        }
        result = score_node(state)
        assert len(result["scored_articles"]) == 1
        art = result["scored_articles"][0]
        assert art["sentiment"] == "neutral"
        assert art["sentiment_value"] == 0

    @patch("nodes.scorer.NewsCache")
    def test_duplicate_article_skipped(self, mock_cache_cls):
        mock_cache_cls.compute_hash.return_value = "hash_dup"
        mock_cache_cls.return_value.is_duplicate.return_value = True
        state = {
            "filtered_articles": [self._make_article()],
            "scored_articles": [],
            "duplicate_count": 0,
        }
        result = score_node(state)
        assert len(result["scored_articles"]) == 0
        assert result["duplicate_count"] == 1

    @patch("nodes.scorer.NewsCache")
    @patch("nodes.scorer.score_article")
    def test_all_five_categories(self, mock_score, mock_cache_cls):
        for i, label in enumerate(VALID_SENTIMENTS):
            mock_score.return_value = {
                "label": label, "latency_ms": 5000.0,
                "raw_response": label, "done_reason": "stop",
                "retry_used": False,
            }
            mock_cache_cls.compute_hash.return_value = f"hash_{i}"
            mock_cache_cls.return_value.is_duplicate.return_value = False
            state = {
                "filtered_articles": [self._make_article(url=f"http://test.com/{label}")],
                "scored_articles": [],
                "duplicate_count": 0,
            }
            result = score_node(state)
            art = result["scored_articles"][0]
            assert art["sentiment"] == label
            assert art["sentiment_value"] == SENTIMENT_VALUE_MAP[label]

    @patch("nodes.scorer.NewsCache")
    @patch("nodes.scorer.score_article")
    def test_article_preserves_language_field(self, mock_score, mock_cache_cls):
        mock_score.return_value = {
            "label": "bullish", "latency_ms": 4000.0,
            "raw_response": "bullish", "done_reason": "stop",
            "retry_used": False,
        }
        mock_cache_cls.compute_hash.return_value = "hash_lang"
        mock_cache_cls.return_value.is_duplicate.return_value = False
        art = self._make_article()
        art["idioma_detectado"] = "es"
        state = {
            "filtered_articles": [art],
            "scored_articles": [],
            "duplicate_count": 0,
        }
        result = score_node(state)
        scored_art = result["scored_articles"][0]
        assert scored_art["idioma_detectado"] == "es"
        assert scored_art["feed_origen"] == "Test"


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
