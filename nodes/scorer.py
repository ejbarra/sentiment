import json
import logging
import time

import requests

from config import (
    NO_EFFECT,
    OLLAMA_BASE_URL,
    OLLAMA_MODEL,
    OLLAMA_NUM_CTX,
    OLLAMA_NUM_PREDICT,
    OLLAMA_TEMPERATURE,
    OLLAMA_TIMEOUT,
    OLLAMA_TOP_P,
    SENTIMENT_VALUE_MAP,
    UNCLEAR,
    VALID_SENTIMENTS,
)
from news_cache import NewsCache
from nodes.sign_check import sign_is_doubtful
from state import PipelineState

logger = logging.getLogger(__name__)

# El criterio es el PRECIO del crudo, no si la noticia es buena o mala, y hace falta una via
# concreta (oferta, demanda o el propio precio). Sin eso el modelo daba direccion a noticias de
# gas, contratos o victimas de guerra. Si cambias este texto, los ejemplos o el modelo, mide de
# nuevo con titulares que no hayas usado para ajustarlo.
SYSTEM_PROMPT = """You classify news by its likely effect on the PRICE OF CRUDE OIL (WTI/Brent) over the next few days. Judge the price direction, not whether the news is good or bad for people, companies or economies.

Price UP (bullish): supply lost or threatened (attacks on tankers, refineries, fields or ports; military strikes or blockades involving Iran, Gulf producers, Russia or their shipping lanes; new sanctions on exporters; outages; hurricanes in producing areas; OPEC+ cuts), falling crude inventories, stronger demand, or a report that oil prices are rising.
Price DOWN (bearish): more supply (output hikes, new export routes, record production, reserve releases, sanctions lifted or waived, blocked shipping resuming), ceasefires, talks or de-escalation, rising crude inventories, weaker demand or lower demand or price forecasts, or a report that oil prices are falling.
neutral: everything else, even if it mentions oil, energy or war:
- natural gas and LNG, gold and metals, electricity, renewables, nuclear
- company news: contracts, projects, results, acquisitions, shares, appointments
- human, legal or political stories about a conflict that do not change oil supply (victims, protests, trials, aid, funerals, diplomacy between countries that do not export oil)
- stock markets, currencies, explainers, periodic reports or price pages that do not say what changed
A dramatic headline is not enough: there must be a concrete effect on crude supply, crude demand or its price.

Use "bullish"/"bearish" for a strong direct effect and "medium bullish"/"medium bearish" for a moderate or indirect one. The news may be in English or Spanish.

Reply with JSON. "reason": at most 15 words on the effect on crude supply, demand or price. "channel": what the news changes: "supply" (barrels lost, added or at risk), "demand", "price report" (it says how oil prices moved) or "none". If "none", the sentiment is neutral.

Examples (channel, sentiment):
"Shell ships first LNG cargo from new Canadian terminal" -> none, neutral (LNG is not crude)
"TechnipFMC wins subsea contract offshore Angola" -> none, neutral (company news)
"Small offshore field starts production in Vietnam" -> none, neutral (too small to move world prices)
"Families mourn victims of strike in Beirut" -> none, neutral (no oil supply involved)
"Senate debates military aid package for Taiwan" -> none, neutral
"Wall Street opens higher as traders weigh war and earnings" -> none, neutral (stock market)
"What is OPEC and how does it work?" -> none, neutral (explainer)
"Oil flat as traders weigh supply risks" -> price report, neutral (price did not move)
"Drones hit export terminal in Novorossiysk" -> supply, bullish (barrels lost)
"Missiles fired at US base in Qatar" -> supply, medium bullish (risk to Gulf supply)
"Nigerian oil workers call off strike" -> supply, medium bearish (barrels return)
"Tehran and Washington agree to resume talks" -> supply, medium bearish (risk falls)
"Crude climbs 3% to two-month high" -> price report, bullish
"El Brent retrocede un 2%" -> price report, bearish"""

# Ollama obliga al modelo a cumplir este esquema. El orden importa: primero razona el
# efecto, luego dice por que via, y solo entonces decide la etiqueta.
RESPONSE_SCHEMA = {
    "type": "object",
    "properties": {
        "reason": {"type": "string"},
        "channel": {"type": "string", "enum": ["supply", "demand", "price report", NO_EFFECT]},
        "sentiment": {"type": "string", "enum": list(VALID_SENTIMENTS)},
    },
    "required": ["reason", "channel", "sentiment"],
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


def parse_response(content: str | None) -> tuple[str, str, str] | None:
    """Devuelve (etiqueta, razon, via), o None si la respuesta no es valida."""
    try:
        data = json.loads(content or "")
        label = data["sentiment"].strip().lower()
        reason = str(data.get("reason", "")).strip()
    except (ValueError, KeyError, TypeError, AttributeError):
        return None
    if label not in VALID_SENTIMENTS:
        return None
    channel = data.get("channel", "")
    if channel == NO_EFFECT:
        label = "neutral"  # si no hay via de efecto sobre el crudo, no hay direccion
    return label, reason, channel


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
            label, reason, channel = parsed
            if sign_is_doubtful(title, SENTIMENT_VALUE_MAP[label], channel):
                logger.info("sign_doubtful label=%s title=%s", label, title[:60])
                label, reason, channel = "neutral", f"first read as {label}: {reason}", UNCLEAR
            return {
                "label": label,
                "reason": reason,
                "channel": channel,
                "latency_ms": (time.time() - start) * 1000,
                "retry_used": attempt > 0,
                "error": "",
            }
        error = f"respuesta invalida: {(content or '')[:100]!r}"

    return {
        "label": None,
        "reason": "",
        "channel": "",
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
        article["channel"] = result["channel"]

        cache.store(article["article_hash"], title, article.get("source", ""), label, value,
                    article.get("published", ""), result["channel"])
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
