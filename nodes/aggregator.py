from config import NO_EFFECT, NOT_COUNTED, ROLLING_HALF_LIFE_HOURS, UNCLEAR
from nodes.price_news import tells_price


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
    noticias y su actualidad la de la mas nueva. Pesa mas cuanto mas fuerte es, y la mitad
    cada ROLLING_HALF_LIFE_HOURS horas.
    """
    if not articles:
        return {"signal": "no data", "score": 0.0, "articles": 0, "events": 0, "drivers": []}

    groups: dict[str, list[dict]] = {}
    for article in articles:
        groups.setdefault(article["event_id"] or article["article_hash"], []).append(article)

    events = []
    for members in groups.values():
        value = sum(a["sentiment_value"] for a in members) / len(members)
        age = min(a["age_hours"] for a in members)
        # 0 -> 0.5, 1 -> 1.0, 2 -> 1.5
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
        drivers.append(f"[{label}] {newest['title']} ({newest['source']}{others}, {age:.0f}h ago)")
    return {"signal": _aggregate_to_signal(score), "score": score, "articles": len(articles),
            "events": len(groups), "drivers": drivers}


def split_signals(articles: list[dict]) -> dict:
    """Dos lecturas de las mismas noticias: lo que pasa con el crudo y lo que hizo su precio."""
    counted = [a for a in articles if a["channel"] not in NOT_COUNTED]
    return {
        "facts": rolling_signal([a for a in counted if not tells_price(a["title"], a["channel"])]),
        "price": rolling_signal([a for a in counted if tells_price(a["title"], a["channel"])]),
        "no_effect": sum(a["channel"] == NO_EFFECT for a in articles),
        "unclear": sum(a["channel"] == UNCLEAR for a in articles),
    }
