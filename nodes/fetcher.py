import calendar
import logging
import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import feedparser
import requests

from config import (
    FEED_RETRY_COOLDOWN_HOURS,
    FEED_RETRY_MAX_FAILURES,
    MAX_ARTICLES_PER_FEED,
    REQUEST_TIMEOUT,
    USER_AGENT,
)
from feeds import BLOCKED_OUTLETS, RSS_FEEDS
from nodes.filter import names_oil
from nodes.price_news import tells_price
from state import PipelineState

logger = logging.getLogger(__name__)

_feed_failures: dict[str, int] = {}
_feed_disabled_until: dict[str, float] = {}


_URL_DATE = re.compile(r"/(20\d{2})/(\d{1,2})/(\d{1,2})/")


def _published_iso(entry: dict) -> str:
    """Fecha de publicacion en ISO UTC, o "" si el feed no la da.

    Los RSS usan formatos distintos (RFC 822 casi siempre); feedparser ya los
    normaliza a UTC en *_parsed. World Oil no manda fecha, pero la lleva en la URL.
    """
    parsed = entry.get("published_parsed") or entry.get("updated_parsed")
    if parsed:
        return datetime.fromtimestamp(calendar.timegm(parsed), timezone.utc).isoformat()
    match = _URL_DATE.search(entry.get("link", ""))
    if match:
        try:
            day = datetime(*map(int, match.groups()), tzinfo=timezone.utc)
        except ValueError:
            return ""
        # Solo se conoce el dia: se toma su final, sin pasar de ahora.
        return min(day + timedelta(days=1), datetime.now(timezone.utc)).isoformat()
    return ""


def _parse_entry(entry: dict, source_name: str) -> dict:
    return {
        "title":   entry.get("title", "").strip(),
        "summary": entry.get("summary", entry.get("description", "")).strip(),
        "url":     entry.get("link", ""),
        "source":  source_name,
        "published": _published_iso(entry),
        "relevance_score":    0.0,
        "matched_categories": [],
        "llm_summary":        "",
        "article_hash":       "",
        "sentiment":          "",
        "sentiment_score":    0.0,
        "sentiment_value":    0,
        "channel":            "",
        "impact_level":       "",
        "impact_reason":      "",
        "reading":            "",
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


def _fetch_feed(feed: dict) -> list[dict]:
    """Descarga un feed y devuelve sus articulos mas recientes primero."""
    feed_name = feed["name"]
    if not _is_feed_available(feed_name):
        logger.debug("feed_skipped name=%s (disabled)", feed_name)
        return []

    try:
        resp = requests.get(
            feed["url"],
            headers={"User-Agent": USER_AGENT},
            timeout=REQUEST_TIMEOUT,
        )
        resp.raise_for_status()
        articles = [_parse_entry(e, feed_name) for e in feedparser.parse(resp.content).entries]
    except Exception as exc:
        _record_feed_failure(feed_name)
        logger.warning("feed=%s error=%s failures=%d", feed_name, exc, _feed_failures.get(feed_name, 0))
        return []

    _feed_failures[feed_name] = 0
    articles = [a for a in articles if a["title"]]
    if not articles:
        logger.warning("feed=%s responde pero no trae articulos (URL cambiada?)", feed_name)
    # Google News agrega " - Medio" al final del titular.
    articles = [a for a in articles if not a["title"].rsplit(" - ", 1)[-1].startswith(BLOCKED_OUTLETS)]
    if feed.get("only_oil"):
        articles = [a for a in articles if names_oil(a["title"])]
    if feed.get("no_prices"):
        articles = [a for a in articles if not tells_price(a["title"])]
    # Google News ordena por relevancia, no por fecha: sin esto el tope se llena de notas viejas.
    articles.sort(key=lambda a: a["published"], reverse=True)
    articles = articles[:feed.get("limit", MAX_ARTICLES_PER_FEED)]
    logger.info("feed=%s articles=%d", feed_name, len(articles))
    return articles


def fetch_node(state: PipelineState) -> PipelineState:
    with ThreadPoolExecutor(max_workers=8) as pool:
        all_articles = [a for batch in pool.map(_fetch_feed, RSS_FEEDS) for a in batch]

    state["raw_articles"]            = all_articles
    state["filtered_articles"]       = []
    state["scored_articles"]         = []
    state["discarded_count"]         = 0
    state["duplicate_count"]         = 0
    state["failed_count"]            = 0
    state["expired_count"]           = 0
    state["language_discarded_count"] = 0
    state["run_timestamp"]           = datetime.now(timezone.utc).isoformat()

    logger.info("fetch_node total_raw=%d feeds_active=%d", len(all_articles), len(RSS_FEEDS))
    return state
