import logging
import re
from datetime import datetime, timezone

from config import ROLLING_WINDOW_HOURS, TITLE_SIMILARITY
from news_cache import NewsCache
from state import PipelineState

logger = logging.getLogger(__name__)


def _title_words(title: str, source: str) -> set[str]:
    if source.startswith("GNews"):
        title = title.rsplit(" - ", 1)[0]  # Google News agrega " - Medio" al final
    return set(re.findall(r"\w+", title.lower()))


def _same_story(a: set[str], b: set[str]) -> bool:
    return bool(a and b) and len(a & b) / len(a | b) >= TITLE_SIMILARITY


def dedup_node(state: PipelineState) -> PipelineState:
    """Quita lo ya analizado en corridas previas y la misma nota repetida entre feeds.

    Va antes del LLM para no gastar llamadas en articulos que se van a descartar.
    """
    cache = NewsCache()
    fresh: list[dict] = []
    # Los titulares recientes tambien cuentan: la misma nota en otro medio, horas despues,
    # no debe sumar dos veces en la señal acumulada.
    recent = cache.recent(datetime.now(timezone.utc), ROLLING_WINDOW_HOURS)
    seen: list[set[str]] = [_title_words(a["title"], a["source"]) for a in recent]

    for article in state["filtered_articles"]:
        article["article_hash"] = NewsCache.compute_hash(article["title"], article.get("url", ""))
        words = _title_words(article["title"], article.get("source", ""))
        if cache.is_duplicate(article["article_hash"]) or any(_same_story(words, s) for s in seen):
            logger.info("duplicate_skipped title=%s", article["title"][:60])
            continue
        seen.append(words)
        fresh.append(article)

    cache.close()
    state["duplicate_count"] = len(state["filtered_articles"]) - len(fresh)
    state["filtered_articles"] = fresh
    logger.info("dedup_node new=%d duplicates=%d", len(fresh), state["duplicate_count"])
    return state
