import logging
import re
import time

import requests

from config import SENTIMENT_VALUE_MAP
from news_cache import NewsCache
from state import PipelineState

logger = logging.getLogger(__name__)

OLLAMA_CHAT_URL = "http://localhost:11434/api/chat"
MODEL_NAME = "qwen3.5:9b"
VALID_LABELS = {"bullish", "medium bullish", "neutral", "medium bearish", "bearish"}
TIMEOUT_SECONDS = 60
NUM_PREDICT = 512

SYSTEM_PROMPT = (
    "You are a financial sentiment classifier for crude oil news. "
    "Output ONLY ONE label from this list: bullish, medium bullish, neutral, medium bearish, bearish. "
    "No punctuation. No capitals. No explanation. No extra text. Just the label."
)


def build_payload(title: str, body: str) -> dict:
    """Construye el payload exacto para /api/chat."""
    news_text = f"Title: {title}\nContent: {body}"[:1000]

    return {
        "model": MODEL_NAME,
        "messages": [
            {
                "role": "system",
                "content": SYSTEM_PROMPT
            },
            {
                "role": "user",
                "content": f"Classify the sentiment of this oil news.\n\n{news_text}"
            }
        ],
        "stream": False,
        "think": False,
        "options": {
            "temperature": 0.0,
            "num_predict": NUM_PREDICT,
            "top_p": 0.9
        }
    }


def extract_response(response_data: dict) -> str:
    """Extrae el contenido del mensaje de la respuesta de /api/chat."""
    message = response_data.get("message", {})
    content = message.get("content", "")
    if content is None:
        content = ""
    return content


def parse_done_reason(response_data: dict) -> str:
    """Extrae done_reason para debugging."""
    return response_data.get("done_reason", "unknown")


def clean_label(raw: str) -> str:
    """
    Limpia la respuesta cruda del modelo hasta obtener una etiqueta válida.
    Maneja tokens internos de Qwen (<think>, <think>, etc.) por si num_predict
    aún resultara insuficiente en algún caso extremo.
    """
    if not raw:
        return ""

    cleaned = raw.strip().lower()

    # 1. Eliminar tokens internos de Qwen
    cleaned = re.sub(r'<\|.*?\|>', '', cleaned)     # </think>, </think>

    # 2. Eliminar cualquier otro tag XML/HTML residual
    cleaned = re.sub(r'<[^>]+>', '', cleaned)

    # 3. Eliminar puntuación y caracteres especiales
    cleaned = re.sub(r'[^a-z\s]', '', cleaned)

    # 4. Colapsar espacios múltiples
    cleaned = ' '.join(cleaned.split())

    # 5. Verificar coincidencia exacta
    if cleaned in VALID_LABELS:
        return cleaned

    # 6. Buscar si contiene alguna etiqueta válida como substring
    for label in sorted(VALID_LABELS, key=len, reverse=True):
        if label in cleaned:
            return label

    # 7. Si nada coincide, devolver vacío
    return ""


def score_article(title: str, body: str) -> dict:
    """
    Clasifica una noticia. Retorna dict con:
    {
        "label": str,        # etiqueta válida o "neutral" en fallback
        "latency_ms": float, # latencia en milisegundos
        "raw_response": str, # respuesta cruda para debugging
        "done_reason": str,  # reason del modelo
        "retry_used": bool   # si se usó reintento
    }
    """
    payload = build_payload(title, body)
    retry_used = False
    raw = ""
    done_reason = ""
    total_latency_ms = 0.0

    # --- Intento 1 ---
    start = time.time()
    try:
        resp = requests.post(OLLAMA_CHAT_URL, json=payload, timeout=TIMEOUT_SECONDS)
        resp.raise_for_status()
        data = resp.json()
        latency_ms = (time.time() - start) * 1000
        total_latency_ms = latency_ms

        raw = extract_response(data)
        done_reason = parse_done_reason(data)
        label = clean_label(raw)

        logger.debug(
            "Attempt 1: raw='%s' done_reason=%s label='%s' latency=%.0fms",
            raw[:200], done_reason, label, latency_ms,
        )

        if label:
            return {
                "label": label,
                "latency_ms": total_latency_ms,
                "raw_response": raw,
                "done_reason": done_reason,
                "retry_used": False,
                "success": True,
            }

        logger.warning("Empty label on attempt 1, retrying with temp=0.1. done_reason=%s", done_reason)

    except requests.exceptions.Timeout:
        total_latency_ms = (time.time() - start) * 1000
        logger.error("Timeout after %ds on attempt 1. Title: %s", TIMEOUT_SECONDS, title[:100])
        return {
            "label": "neutral",
            "latency_ms": total_latency_ms,
            "raw_response": raw,
            "done_reason": "timeout_attempt1",
            "retry_used": False,
            "success": False,
        }
    except Exception as e:
        total_latency_ms = (time.time() - start) * 1000
        logger.error("Exception on attempt 1: %s: %s", type(e).__name__, e)
        return {
            "label": "neutral",
            "latency_ms": total_latency_ms,
            "raw_response": str(e),
            "done_reason": "exception_attempt1",
            "retry_used": False,
            "success": False,
        }

    # --- Intento 2 (reintento con temperatura 0.1) ---
    retry_used = True
    payload["options"]["temperature"] = 0.1

    start2 = time.time()
    try:
        resp2 = requests.post(OLLAMA_CHAT_URL, json=payload, timeout=TIMEOUT_SECONDS)
        resp2.raise_for_status()
        data2 = resp2.json()
        latency_ms2 = (time.time() - start2) * 1000
        total_latency_ms += latency_ms2

        raw2 = extract_response(data2)
        done_reason2 = parse_done_reason(data2)
        label2 = clean_label(raw2)

        logger.debug(
            "Attempt 2: raw='%s' done_reason=%s label='%s' latency=%.0fms",
            raw2[:200], done_reason2, label2, latency_ms2,
        )

        if label2:
            return {
                "label": label2,
                "latency_ms": total_latency_ms,
                "raw_response": raw2,
                "done_reason": done_reason2,
                "retry_used": True,
                "success": True,
            }

        # --- Fallback final ---
        logger.error(
            "All attempts failed. Title: %s. "
            "Attempt1: done_reason=%s raw='%s'. "
            "Attempt2: done_reason=%s raw='%s'",
            title[:100], done_reason, raw[:100], done_reason2, raw2[:100],
        )
        return {
            "label": "neutral",
            "latency_ms": total_latency_ms,
            "raw_response": raw2 if raw2 else raw,
            "done_reason": done_reason2 if done_reason2 else done_reason,
            "retry_used": True,
            "success": False,
        }

    except requests.exceptions.Timeout:
        total_latency_ms += (time.time() - start2) * 1000
        logger.error("Timeout on attempt 2. Title: %s", title[:100])
        return {
            "label": "neutral",
            "latency_ms": total_latency_ms,
            "raw_response": raw,
            "done_reason": "timeout_attempt2",
            "retry_used": True,
            "success": False,
        }
    except Exception as e:
        total_latency_ms += (time.time() - start2) * 1000
        logger.error("Exception on attempt 2: %s: %s", type(e).__name__, e)
        return {
            "label": "neutral",
            "latency_ms": total_latency_ms,
            "raw_response": str(e),
            "done_reason": "exception_attempt2",
            "retry_used": True,
            "success": False,
        }


def _infer_impact_level(sentiment_value: int) -> str:
    abs_val = abs(sentiment_value)
    if abs_val >= 2:
        return "high"
    elif abs_val == 1:
        return "medium"
    return "low"


def score_node(state: PipelineState) -> PipelineState:
    cache = NewsCache()
    articles = state["filtered_articles"]
    scored: list[dict] = []
    total_latency = 0.0
    retries = 0

    for article in articles:
        article_hash = NewsCache.compute_hash(article.get("title", ""), article.get("url", ""))
        article["article_hash"] = article_hash

        if cache.is_duplicate(article_hash):
            logger.info("duplicate_skipped hash=%s title=%s", article_hash[:12], article["title"][:50])
            continue

        title = article.get("title", "")
        body = article.get("llm_summary") or article.get("summary", "")

        result = score_article(title, body)

        label = result["label"]
        sentiment_value = SENTIMENT_VALUE_MAP[label]

        article["sentiment"] = label
        article["sentiment_score"] = float(sentiment_value)
        article["sentiment_value"] = sentiment_value
        article["impact_level"] = _infer_impact_level(sentiment_value)
        article["impact_reason"] = f"LLM classified as {label}"

        if result.get("success", True):
            cache.store(article_hash, title, article.get("source", ""), label, sentiment_value)
        else:
            logger.warning(
                "scoring_failed_not_cached hash=%s title=%s done_reason=%s",
                article_hash[:12], title[:50], result["done_reason"],
            )

        total_latency += result["latency_ms"]
        if result["retry_used"]:
            retries += 1

        logger.info(
            "scored source=%s lang=%s sentiment=%s value=%d latency_ms=%.0f "
            "done_reason=%s retry=%s raw='%s'",
            article["source"], article.get("idioma_detectado", "?"),
            label, sentiment_value, result["latency_ms"],
            result["done_reason"], result["retry_used"],
            result["raw_response"][:80],
        )

        scored.append(article)

    cache.close()
    state["scored_articles"] = scored
    state["duplicate_count"] = len(articles) - len(scored)

    if scored:
        avg_latency = total_latency / len(scored)
        logger.info(
            "scoring_complete total=%d retries=%d avg_latency_ms=%.0f",
            len(scored), retries, avg_latency,
        )

    return state
