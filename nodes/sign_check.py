"""Segunda pregunta, mas simple, para detectar noticias con el signo al reves.

A veces el clasificador razona bien ("la reapertura reduce el riesgo") y aun asi responde
"bullish". Aqui se le pregunta solo por los barriles, o solo por el precio si el titular habla del
precio. Si contradice el signo, la noticia no cuenta en la señal: usar esta respuesta para corregir
no mejoro nada en titulares nuevos, porque en los desacuerdos acierta tantas veces una como otra.
"""
import json
import logging

import requests

from config import OLLAMA_BASE_URL, OLLAMA_MODEL, OLLAMA_NUM_CTX, OLLAMA_TIMEOUT
from nodes.price_news import tells_price

logger = logging.getLogger(__name__)

SUPPLY_PROMPT = """You check one thing about a news headline: compared with the day before the news, does it mean MORE or LESS crude oil available to buyers?

"less": barrels lost, blocked, sanctioned or put in danger; attacks on tankers, ports, fields or refineries; escalation; talks or truces failing; output hikes paused; inventories falling; demand growing.
"more": barrels added, resuming, recovering or freed from sanctions; shipping or pipelines reopening; attacks ending, denied or ruled out; talks, truces, de-escalation; output hikes; inventories rising; demand shrinking.
"same": none of these.

If the headline has two parts, judge the one that is the news. Reply with JSON."""

PRICE_PROMPT = """You check one thing about a news headline: what does it say the crude oil price (WTI, Brent) did, or is forecast to do?

"up": it rises, gains, rebounds or reaches a high.
"down": it falls, slips, retreats or reaches a low.
"flat": it is steady or little changed, or the headline gives no direction.

The reason given for the move does not matter, only the move. If the headline compares two periods, judge the most recent move. The headline may be in English or Spanish. Reply with JSON."""

# {respuesta: signo que le corresponde al precio}
SUPPLY_ANSWERS = {"less": 1, "more": -1, "same": 0}
PRICE_ANSWERS = {"up": 1, "down": -1, "flat": 0}


def _ask(prompt: str, field: str, answers: dict[str, int], title: str) -> int:
    resp = requests.post(
        f"{OLLAMA_BASE_URL}/api/chat",
        json={
            "model": OLLAMA_MODEL,
            "messages": [
                {"role": "system", "content": prompt},
                {"role": "user", "content": f"Title: {title}"},
            ],
            "stream": False,
            "think": False,
            "format": {
                "type": "object",
                "properties": {field: {"type": "string", "enum": list(answers)}},
                "required": [field],
            },
            "options": {"temperature": 0.0, "num_predict": 60, "num_ctx": OLLAMA_NUM_CTX},
        },
        timeout=OLLAMA_TIMEOUT,
    )
    resp.raise_for_status()
    return answers[json.loads(resp.json()["message"]["content"])[field]]


def sign_is_doubtful(title: str, value: int, channel: str) -> bool:
    """True si la segunda pregunta da el signo contrario al del clasificador."""
    about_price = tells_price(title, channel)
    if not value or not (about_price or channel == "supply"):
        return False
    headline = title.rsplit(" - ", 1)[0]  # sin el medio que agrega Google News
    try:
        if about_price:
            sign = _ask(PRICE_PROMPT, "price", PRICE_ANSWERS, headline)
        else:
            sign = _ask(SUPPLY_PROMPT, "crude_available", SUPPLY_ANSWERS, headline)
    except (requests.exceptions.RequestException, ValueError, KeyError, TypeError) as exc:
        logger.warning("sign_check_failed title=%s error=%s", title[:60], exc)
        return False
    return sign * value < 0
