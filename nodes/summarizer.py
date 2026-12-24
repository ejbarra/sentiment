import html
import json
import logging
import re
import urllib.request

from config import (
    OLLAMA_BASE_URL,
    OLLAMA_MODEL,
    OLLAMA_NUM_CTX,
    OLLAMA_TEMPERATURE,
    OLLAMA_TIMEOUT,
    OLLAMA_TOP_P,
    SUMMARIZE_MIN_CHARS,
)
from state import PipelineState

logger = logging.getLogger(__name__)

SYSTEM_PROMPT = """You are a financial analyst specialized in oil and energy markets.
Your task is to summarize news articles that may affect crude oil prices (WTI/Brent).

Rules:
- Respond ONLY with a JSON object, no markdown, no preamble.
- Keep the summary under 80 words.
- Focus on the direct or indirect impact on oil supply, demand, or price.
- The article may be in English or Spanish. Summarize in its original language.
- JSON schema: {"summary": "string"}
"""


def _plain_text(text: str) -> str:
    """Quita el HTML que traen muchos RSS (Google News manda solo enlaces)."""
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", text)).split())


def _call_ollama(title: str, text: str) -> str:
    user_msg = f"Title: {title}\n\nContent: {text[:6000]}"
    payload = json.dumps({
        "model": OLLAMA_MODEL,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": user_msg},
        ],
        "stream": False,
        "think": False,
        "options": {
            "temperature": OLLAMA_TEMPERATURE,
            "top_p": OLLAMA_TOP_P,
            "num_ctx": OLLAMA_NUM_CTX,
        },
    }).encode()

    req = urllib.request.Request(
        f"{OLLAMA_BASE_URL}/api/chat",
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=OLLAMA_TIMEOUT) as resp:
        data = json.loads(resp.read())

    raw = data["message"]["content"].strip()

    if raw.startswith("```"):
        raw = raw.split("```")[1]
        if raw.startswith("json"):
            raw = raw[4:]
    raw = raw.strip()

    parsed = json.loads(raw)
    return parsed.get("summary", raw)


def summarize_node(state: PipelineState) -> PipelineState:
    articles = state["filtered_articles"]

    for article in articles:
        text = _plain_text(article["summary"])
        if len(text) < SUMMARIZE_MIN_CHARS:
            article["llm_summary"] = text
            continue
        try:
            summary = _call_ollama(article["title"], text)
            article["llm_summary"] = summary
            logger.info(
                "summarized source=%s lang=%s title=%s",
                article["source"], article.get("idioma_detectado", "?"), article["title"][:50],
            )
        except Exception as exc:
            logger.warning("summarize_error title=%s error=%s", article["title"][:50], exc)
            article["llm_summary"] = text[:SUMMARIZE_MIN_CHARS]

    state["filtered_articles"] = articles
    return state
