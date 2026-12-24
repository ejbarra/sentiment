import json
import logging
import time

import requests

from config import (
    OLLAMA_BASE_URL,
    OLLAMA_MODEL,
    OLLAMA_NUM_CTX,
    OLLAMA_NUM_PREDICT,
    OLLAMA_TEMPERATURE,
    OLLAMA_TIMEOUT,
    OLLAMA_TOP_P,
    SENTIMENT_VALUE_MAP,
    VALID_SENTIMENTS,
)
from news_cache import NewsCache
from state import PipelineState

logger = logging.getLogger(__name__)

# El criterio es el PRECIO del crudo, no si la noticia es buena o mala. Sin esa
# aclaracion el modelo marcaba "ataque a petroleros" o "el Brent supera $96" como bearish.
SYSTEM_PROMPT = """You classify news by its likely effect on the PRICE OF CRUDE OIL (WTI/Brent) over the next few days. Judge the price direction, not whether the news is good or bad for people, companies or economies.

Price UP (bullish): supply lost or threatened (attacks on tankers, refineries, fields or ports; war escalation or blockades around producers or shipping lanes; sanctions on exporters; outages; hurricanes in producing areas; OPEC+ cuts), falling crude inventories, stronger demand, or a report that oil prices are rising.
Price DOWN (bearish): more supply (output hikes, new export routes, record production, reserve releases, sanctions lifted), ceasefires or de-escalation, rising inventories, weaker demand or lower demand forecasts, or a report that oil prices are falling.
neutral: no clear effect on crude prices. This includes company contracts, acquisitions, renewables, technology, gold, politics or conflict unrelated to oil supply, and routine data pages without figures.

Use "bullish"/"bearish" for a strong direct effect and "medium bullish"/"medium bearish" for a moderate or indirect one. The news may be in English or Spanish.

Reply with JSON. "reason": at most 15 words on the effect on crude supply, demand or price."""

# Ollama obliga al modelo a cumplir este esquema. "reason" va primero para que
# decida la etiqueta despues de razonar el efecto.
RESPONSE_SCHEMA = {
    "type": "object",
    "properties": {
        "reason": {"type": "string"},
        "sentiment": {"type": "string", "enum": list(VALID_SENTIMENTS)},
    },
    "required": ["reason", "sentiment"],
}


def build_payload(title: str, body: str, temperature: float = OLLAMA_TEMPERATURE) -> dict:
    """Construye el payload para /api/chat."""
    news_text = f"Title: {title}\nContent: {body}" if body else f"Title: {title}"
    return {
        "model": OLLAMA_MODEL,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": news_text[:1500]},
        ],
        "stream": False,
        "think": False,
        "format": RESPONSE_SCHEMA,
        "options": {
            "temperature": temperature,
            "top_p": OLLAMA_TOP_P,
            "num_predict": OLLAMA_NUM_PREDICT,
            "num_ctx": OLLAMA_NUM_CTX,
        },
    }


def parse_response(content: str | None) -> tuple[str, str] | None:
    """Devuelve (etiqueta, razon), o None si la respuesta no es valida."""
    try:
        data = json.loads(content or "")
        label = data["sentiment"].strip().lower()
        reason = str(data.get("reason", "")).strip()
    except (ValueError, KeyError, TypeError, AttributeError):
        return None
    return (label, reason) if label in VALID_SENTIMENTS else None


def score_article(title: str, body: str) -> dict:
    """Clasifica una noticia, con un reintento.

    "label" es None si el modelo no dio una respuesta valida. Nunca se inventa
    un "neutral": eso escondia los errores dentro de la senal.
    """
    start = time.time()
    error = ""
    for attempt, temperature in enumerate((OLLAMA_TEMPERATURE, 0.1)):
        try:
            resp = requests.post(
                f"{OLLAMA_BASE_URL}/api/chat",
                json=build_payload(title, body, temperature),
                timeout=OLLAMA_TIMEOUT,
            )
            resp.raise_for_status()
            content = resp.json().get("message", {}).get("content")
        except (requests.exceptions.RequestException, ValueError) as exc:
            error = f"{type(exc).__name__}: {exc}"
            continue
        parsed = parse_response(content)
        if parsed:
            return {
                "label": parsed[0],
                "reason": parsed[1],
                "latency_ms": (time.time() - start) * 1000,
                "retry_used": attempt > 0,
                "error": "",
            }
        error = f"respuesta invalida: {(content or '')[:100]!r}"

    return {
        "label": None,
        "reason": "",
        "latency_ms": (time.time() - start) * 1000,
        "retry_used": True,
        "error": error,
    }


def _infer_impact_level(sentiment_value: int) -> str:
    abs_val = abs(sentiment_value)
    if abs_val >= 2:
        return "high"
    elif abs_val == 1:
        return "medium"
    return "low"


def score_node(state: PipelineState) -> PipelineState:
    articles = state["filtered_articles"]
    cache = NewsCache()
    scored: list[dict] = []
    latencies: list[float] = []

    for article in articles:
        title = article["title"]
        result = score_article(title, article.get("llm_summary") or article.get("summary", ""))
        label = result["label"]

        if label is None:
            # No se cachea: la proxima corrida lo vuelve a intentar.
            logger.error("scoring_failed title=%s error=%s", title[:60], result["error"])
            continue

        value = SENTIMENT_VALUE_MAP[label]
        article["sentiment"] = label
        article["sentiment_score"] = float(value)
        article["sentiment_value"] = value
        article["impact_level"] = _infer_impact_level(value)
        article["impact_reason"] = result["reason"]

        cache.store(article["article_hash"], title, article.get("source", ""), label, value,
                    article.get("published", ""))
        scored.append(article)
        latencies.append(result["latency_ms"])
        logger.info(
            "scored source=%s lang=%s sentiment=%s latency_ms=%.0f retry=%s title=%s",
            article["source"], article.get("idioma_detectado", "?"),
            label, result["latency_ms"], result["retry_used"], title[:60],
        )

    cache.close()
    state["scored_articles"] = scored
    state["failed_count"] = len(articles) - len(scored)

    if scored:
        logger.info(
            "scoring_complete total=%d failed=%d avg_latency_ms=%.0f",
            len(scored), state["failed_count"], sum(latencies) / len(latencies),
        )
    return state
