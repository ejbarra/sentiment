import feedparser
import logging
import requests
import time
from datetime import datetime, timezone

from config import (
    FEED_RETRY_COOLDOWN_HOURS,
    FEED_RETRY_MAX_FAILURES,
    MAX_ARTICLES_PER_FEED,
    REQUEST_TIMEOUT,
)
from feeds import RSS_FEEDS
from state import PipelineState

logger = logging.getLogger(__name__)

_feed_failures: dict[str, int] = {}
_feed_disabled_until: dict[str, float] = {}


def _parse_entry(entry: dict, source_name: str) -> dict:
    return {
        "title":   entry.get("title", "").strip(),
        "summary": entry.get("summary", entry.get("description", "")).strip(),
        "url":     entry.get("link", ""),
        "source":  source_name,
        "published": entry.get("published", entry.get("updated", "")),
        "relevance_score":    0.0,
        "matched_categories": [],
        "llm_summary":        "",
        "article_hash":       "",
        "sentiment":          "",
        "sentiment_score":    0.0,
        "sentiment_value":    0,
        "impact_level":       "",
        "impact_reason":      "",
        "idioma_detectado":   "",
        "feed_origen":        source_name,
    }


def _is_feed_available(feed_name: str) -> bool:
    disabled_until = _feed_disabled_until.get(feed_name, 0.0)
    if disabled_until and time.time() < disabled_until:
        return False
    if disabled_until and time.time() >= disabled_until:
        _feed_failures[feed_name] = 0
        _feed_disabled_until[feed_name] = 0.0
        logger.info("feed_retry name=%s cooldown expired — re-enabling", feed_name)
    return True


def _record_feed_failure(feed_name: str) -> None:
    _feed_failures[feed_name] = _feed_failures.get(feed_name, 0) + 1
    if _feed_failures[feed_name] >= FEED_RETRY_MAX_FAILURES:
        cooldown = time.time() + FEED_RETRY_COOLDOWN_HOURS * 3600
        _feed_disabled_until[feed_name] = cooldown
        logger.warning(
            "feed_disabled name=%s failures=%d cooldown_hours=%d",
            feed_name, _feed_failures[feed_name], FEED_RETRY_COOLDOWN_HOURS,
        )


def fetch_node(state: PipelineState) -> PipelineState:
    all_articles: list[dict] = []

    for feed in RSS_FEEDS:
        feed_name = feed["name"]

        if not _is_feed_available(feed_name):
            logger.debug("feed_skipped name=%s (disabled)", feed_name)
            continue

        try:
            resp = requests.get(
                feed["url"],
                headers={"User-Agent": "OilSentimentBot/2.0"},
                timeout=REQUEST_TIMEOUT,
            )
            resp.raise_for_status()
            parsed = feedparser.parse(resp.content)
            entries = parsed.entries[:MAX_ARTICLES_PER_FEED]
            for entry in entries:
                article = _parse_entry(entry, feed_name)
                if article["title"]:
                    all_articles.append(article)
            _feed_failures[feed_name] = 0
            logger.info("feed=%s articles=%d", feed_name, len(entries))
        except Exception as exc:
            _record_feed_failure(feed_name)
            logger.warning("feed=%s error=%s failures=%d", feed_name, exc, _feed_failures.get(feed_name, 0))

    state["raw_articles"]            = all_articles
    state["filtered_articles"]       = []
    state["scored_articles"]         = []
    state["discarded_count"]         = 0
    state["duplicate_count"]         = 0
    state["expired_count"]           = 0
    state["language_discarded_count"] = 0
    state["aggregate_signal"]        = ""
    state["aggregate_score"]         = 0.0
    state["top_drivers"]             = []
    state["run_timestamp"]           = datetime.now(timezone.utc).isoformat()

    logger.info("fetch_node total_raw=%d feeds_active=%d", len(all_articles), len(RSS_FEEDS))
    return state
