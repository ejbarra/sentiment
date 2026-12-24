import json
import logging
from datetime import datetime, timezone

import requests

from config import (
    EMBED_MODEL,
    EVENT_CANDIDATE_SIMILARITY,
    NO_EFFECT,
    OLLAMA_BASE_URL,
    OLLAMA_MODEL,
    OLLAMA_NUM_CTX,
    OLLAMA_TIMEOUT,
    ROLLING_WINDOW_HOURS,
)
from news_cache import NewsCache
from state import PipelineState

logger = logging.getLogger(__name__)

MAX_CANDIDATES = 3

SYSTEM_PROMPT = """You decide whether two oil-market headlines report the SAME specific event, so it is not counted twice.
true: the same attack, deal, decision, forecast, statement or data release, even if worded differently, in another language, or if one headline adds the market reaction to it.
false: same topic, region or conflict but different events (a threat and a later attack; strikes on different nights; two general articles about oil prices or shipping risk).
Reply with JSON."""

RESPONSE_SCHEMA = {
    "type": "object",
    "properties": {"same_event": {"type": "boolean"}},
    "required": ["same_event"],
}


def headline(article: dict) -> str:
    title = article["title"]
    return title.rsplit(" - ", 1)[0] if article["source"].startswith("GNews") else title


def embed(texts: list[str]) -> list[list[float]]:
    """Vectores normalizados: su producto es la similitud de significado (0-1)."""
    resp = requests.post(
        f"{OLLAMA_BASE_URL}/api/embed",
        json={"model": EMBED_MODEL, "input": texts},
        timeout=OLLAMA_TIMEOUT,
    )
    resp.raise_for_status()
    return resp.json()["embeddings"]


def same_event(a: str, b: str) -> bool:
    resp = requests.post(
        f"{OLLAMA_BASE_URL}/api/chat",
        json={
            "model": OLLAMA_MODEL,
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": f"A: {a}\nB: {b}"},
            ],
            "stream": False,
            "think": False,
            "format": RESPONSE_SCHEMA,
            "options": {"temperature": 0.0, "num_predict": 30, "num_ctx": OLLAMA_NUM_CTX},
        },
        timeout=OLLAMA_TIMEOUT,
    )
    resp.raise_for_status()
    return json.loads(resp.json()["message"]["content"])["same_event"] is True


def assign_events(articles: list[dict]) -> dict[str, str]:
    """Devuelve {article_hash: event_id} para los articulos que aun no tienen hecho.

    La similitud solo propone candidatos: "se reaviva el conflicto" y "esperanza de paz"
    son textos parecidos y hechos opuestos. Quien decide es el modelo de lenguaje.
    """
    articles = sorted(articles, key=lambda a: a["age_hours"], reverse=True)
    pending = [a for a in articles if not a["event_id"]]
    if not pending:
        return {}
    texts = [headline(a) for a in articles]
    vectors = {a["article_hash"]: v for a, v in zip(articles, embed(texts))}

    # Se compara solo con la primera noticia de cada hecho, para que no se encadenen
    # A~B, B~C, C~D hasta juntar noticias que no tienen relacion.
    leaders: dict[str, dict] = {}
    for article in articles:
        if article["event_id"]:
            leaders.setdefault(article["event_id"], article)

    assigned: dict[str, str] = {}
    for article in pending:
        vector = vectors[article["article_hash"]]
        candidates = []
        for event_id, leader in leaders.items():
            similarity = sum(x * y for x, y in zip(vector, vectors[leader["article_hash"]]))
            opposite = article["sentiment_value"] * leader["sentiment_value"] < 0
            if similarity >= EVENT_CANDIDATE_SIMILARITY and not opposite:
                candidates.append((similarity, event_id, leader))
        candidates.sort(key=lambda c: c[0], reverse=True)

        event_id = article["article_hash"]
        for similarity, candidate_id, leader in candidates[:MAX_CANDIDATES]:
            if same_event(headline(leader), headline(article)):
                event_id = candidate_id
                logger.info("same_event sim=%.2f %s == %s", similarity,
                            article["title"][:50], leader["title"][:50])
                break
        else:
            leaders[event_id] = article
        assigned[article["article_hash"]] = event_id
    return assigned


def group_node(state: PipelineState) -> PipelineState:
    """Une las noticias recientes que cuentan el mismo hecho.

    Trabaja sobre la cache, no solo sobre esta corrida: asi une notas de corridas
    distintas y reintenta las que quedaron sin agrupar si antes hubo un fallo.
    """
    cache = NewsCache()
    try:
        recent = cache.recent(datetime.now(timezone.utc), ROLLING_WINDOW_HOURS)
        # Las que no afectan al crudo no cuentan en la señal: no hace falta agruparlas.
        recent = [a for a in recent if a["channel"] != NO_EFFECT]
        assigned = assign_events(recent)
        cache.set_events(assigned)
        logger.info("group_node articles=%d assigned=%d", len(recent), len(assigned))
    except (requests.exceptions.RequestException, ValueError, KeyError) as exc:
        logger.warning(
            "grouping_failed error=%s — cada noticia cuenta por separado (falta ollama pull %s?)",
            exc, EMBED_MODEL,
        )
    finally:
        cache.close()
    return state
