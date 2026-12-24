import logging

from config import NO_EFFECT, ROLLING_HALF_LIFE_HOURS
from state import PipelineState

logger = logging.getLogger(__name__)

IMPACT_WEIGHT = {"high": 1.5, "medium": 1.0, "low": 0.5}


def _aggregate_to_signal(score: float) -> str:
    if score > 1.5:
        return "bullish"
    elif score > 0.5:
        return "medium bullish"
    elif score < -1.5:
        return "bearish"
    elif score < -0.5:
        return "medium bearish"
    return "neutral"


def rolling_signal(articles: list[dict]) -> dict:
    """Señal de las noticias recientes (ver NewsCache.recent), sin importar en que corrida
    se analizaron.

    Cada hecho cuenta una vez, lo cuenten uno o diez medios. Su valor es el promedio de sus
    noticias y su actualidad la de la mas nueva. El peso por impacto es el de cada corrida,
    y se reduce a la mitad cada ROLLING_HALF_LIFE_HOURS horas. Las noticias sin efecto en el
    crudo no cuentan: como "neutrales" acercarian la señal a cero segun cuantas hubiera ese dia.
    """
    total = len(articles)
    articles = [a for a in articles if a["channel"] != NO_EFFECT]
    ignored = total - len(articles)
    if not articles:
        return {"signal": "no data", "score": 0.0, "articles": 0, "events": 0, "ignored": ignored, "drivers": []}

    groups: dict[str, list[dict]] = {}
    for article in articles:
        groups.setdefault(article["event_id"] or article["article_hash"], []).append(article)

    events = []
    for members in groups.values():
        value = sum(a["sentiment_value"] for a in members) / len(members)
        age = min(a["age_hours"] for a in members)
        # 0 -> 0.5, 1 -> 1.0, 2 -> 1.5: los mismos pesos de IMPACT_WEIGHT.
        weight = (0.5 + abs(value) / 2) * 0.5 ** (age / ROLLING_HALF_LIFE_HOURS)
        events.append((weight, value, age, members))
    score = round(sum(w * v for w, v, _, _ in events) / sum(w for w, _, _, _ in events), 4)

    # Lo que mas empuja la señal: impacto y actualidad a la vez.
    events.sort(key=lambda e: e[0] * abs(e[1]), reverse=True)
    drivers = []
    for _, value, age, members in events[:5]:
        if not value:
            continue
        newest = min(members, key=lambda a: a["age_hours"])
        others = f" +{len(members) - 1} more" if len(members) > 1 else ""
        label = _aggregate_to_signal(value).upper()
        drivers.append(f"[{label}] {newest['title'][:80]} ({newest['source']}{others}, {age:.0f}h ago)")
    return {"signal": _aggregate_to_signal(score), "score": score, "articles": len(articles),
            "events": len(groups), "ignored": ignored, "drivers": drivers}


def aggregate_node(state: PipelineState) -> PipelineState:
    articles = [a for a in state["scored_articles"] if a.get("channel") != NO_EFFECT]

    if not articles:
        state["aggregate_signal"] = "no data"  # no es lo mismo que "neutral"
        state["aggregate_score"] = 0.0
        state["top_drivers"] = []
        logger.info("aggregate_node no relevant articles")
        return state

    total_weight = 0.0
    weighted_sum = 0.0

    for article in articles:
        weight = IMPACT_WEIGHT.get(article.get("impact_level", "low"), 0.5)
        weighted_sum += article["sentiment_score"] * weight
        total_weight += weight

    aggregate_score = weighted_sum / total_weight if total_weight else 0.0
    aggregate_score = round(max(-2.0, min(2.0, aggregate_score)), 4)

    signal = _aggregate_to_signal(aggregate_score)

    high_impact = [a for a in articles if a.get("impact_level") == "high"]
    high_impact.sort(key=lambda a: abs(a["sentiment_score"]), reverse=True)
    top_drivers = [
        f"[{a['sentiment'].upper()}] {a['title'][:80]} ({a['source']})"
        for a in high_impact[:5]
    ]

    state["aggregate_signal"] = signal
    state["aggregate_score"] = aggregate_score
    state["top_drivers"] = top_drivers

    logger.info(
        "aggregate_node signal=%s score=%.4f articles_scored=%d high_impact=%d",
        signal, aggregate_score, len(articles), len(high_impact),
    )
    return state
