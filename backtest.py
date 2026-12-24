"""Compara la señal de sentimiento con el precio real del crudo.

Para cada dia de mercado reconstruye la señal que habria dado el programa a las
13:00 UTC con los titulares del dia anterior (Google News historico) y la compara
con el precio antes y despues de esa hora.

Uso:
    uv run backtest.py                 # ultimos 250 dias de mercado
    uv run backtest.py --days 60
    uv run backtest.py --report-only   # solo analiza lo ya clasificado

Guarda titulares y clasificaciones en backtest_data/, asi que se puede cortar y
seguir despues. Cada modelo y prompt tiene su propio archivo.
"""
import argparse
import hashlib
import json
import random
import re
import statistics as st
import time
from zoneinfo import ZoneInfo
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import feedparser
import requests

from config import NO_EFFECT, NOT_COUNTED, OLLAMA_MODEL, SENTIMENT_VALUE_MAP
from nodes.aggregator import rolling_signal
from nodes.dedup import _same_story, _title_words
from nodes.fetcher import _published_iso
from nodes.filter import _score_article
from nodes.grouper import assign_events
from nodes.price_news import tells_price
from nodes.scorer import SYSTEM_PROMPT, score_article
from nodes.sign_check import PRICE_PROMPT, SUPPLY_PROMPT

DATA = Path(__file__).parent / "backtest_data"
DECISION_HOUR_UTC = 13  # antes de abrir la bolsa de Nueva York
# Titulares por dia y consulta: cotizacion diaria, y hechos que la mueven.
QUERIES = {
    "(WTI OR Brent) crude oil": 4,
    "oil (OPEC OR Hormuz OR tanker OR refinery OR sanctions OR stockpiles)": 6,
}
# Titulares que cuentan lo que el precio ya hizo ("Oil rises 4%...").
# --- Datos ---------------------------------------------------------------

def load_prices(symbol: str, interval: str) -> list[tuple]:
    """[(inicio de la vela, apertura, cierre)] del ultimo año, desde Yahoo Finance."""
    resp = requests.get(
        f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}",
        params={"interval": interval, "range": "1y"},
        headers={"User-Agent": "Mozilla/5.0"}, timeout=20,
    )
    resp.raise_for_status()
    result = resp.json()["chart"]["result"][0]
    quote = result["indicators"]["quote"][0]
    return [
        (datetime.fromtimestamp(t, timezone.utc), o, c)
        for t, o, c in zip(result["timestamp"], quote["open"], quote["close"])
        if o is not None and c is not None
    ]


def price_at(bars: list[tuple], when: datetime) -> float | None:
    """Ultimo cierre conocido en `when`: solo velas ya terminadas, de hace 4 h como mucho."""
    known = [c for t, _, c in bars if when - timedelta(hours=5) <= t <= when - timedelta(hours=1)]
    return known[-1] if known else None


def known_at(entry: dict) -> datetime | None:
    """Momento desde el que es seguro que el titular ya era publico.

    El archivo de Google News casi nunca da la hora: pone medianoche de California.
    Una nota de las 20:00 parece asi de la madrugada, y usarla a las 13:00 seria mirar
    el futuro. Esos titulares cuentan solo desde que termina su dia.
    """
    published = _published_iso(entry)
    if not published:
        return None
    local = datetime.fromisoformat(published).astimezone(ZoneInfo("America/Los_Angeles"))
    if local.hour == local.minute == local.second == 0:
        local += timedelta(days=1)  # medianoche siguiente, tambien si cambia el horario
    return local.astimezone(timezone.utc)


def google_news(query: str, after: date, before: date) -> list[dict]:
    """Titulares del archivo de Google News. Si Google pide ir mas lento, espera."""
    for wait in (30, 60, 120, 240, 0):
        resp = requests.get(
            "https://news.google.com/rss/search",
            params={"q": f"{query} after:{after} before:{before}", "hl": "en-US", "gl": "US", "ceid": "US:en"},
            headers={"User-Agent": "OilSentimentBot/2.0"}, timeout=20,
        )
        if resp.ok or not wait:
            break
        time.sleep(wait)
    resp.raise_for_status()
    return feedparser.parse(resp.content).entries


def fetch_headlines(day: date) -> list[dict]:
    """Titulares que se conocieron en las 24 h previas a la hora de decision de `day`."""
    path = DATA / "headlines_v2" / f"{day}.json"
    if path.exists():
        return json.loads(path.read_text())

    end = datetime(day.year, day.month, day.day, DECISION_HOUR_UTC, tzinfo=timezone.utc)
    start = end - timedelta(days=1)
    chosen: list[dict] = []
    seen: list[set[str]] = []
    for query, limit in QUERIES.items():
        found = []
        for entry in google_news(query, start.date(), day):
            known, title = known_at(entry), entry.get("title", "")
            if known and start < known <= end and _score_article(title)[0] >= 0.6:
                found.append({"title": title, "known_at": known.isoformat()})
        # Google ordena por relevancia vista desde hoy; se elige por hash para no
        # heredar que titulares resultaron importantes despues.
        found.sort(key=lambda a: hashlib.sha256(a["title"].encode()).hexdigest())
        taken = 0
        for article in found:
            words = _title_words(article["title"], "GNews")
            if taken < limit and not any(_same_story(words, s) for s in seen):
                seen.append(words)
                chosen.append(article)
                taken += 1
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(chosen, ensure_ascii=False))
    return chosen


def labels_path() -> Path:
    prompt_id = hashlib.sha256((SYSTEM_PROMPT + SUPPLY_PROMPT + PRICE_PROMPT).encode()).hexdigest()[:8]
    return DATA / f"labels_{re.sub(r'[^a-zA-Z0-9.]+', '-', OLLAMA_MODEL)}_{prompt_id}.jsonl"


def load_labels() -> dict[str, str]:
    """{titular: etiqueta}, con NO_EFFECT para los que no cuentan en la señal."""
    path = labels_path()
    if not path.exists():
        return {}
    return {r["title"]: NO_EFFECT if r.get("channel") in NOT_COUNTED else r["label"]
            for r in map(json.loads, path.read_text().splitlines())}


def load_price_titles() -> set[str]:
    """Titulares que cuentan el precio y no un hecho, con la misma regla del programa."""
    if not labels_path().exists():
        return set()
    rows = map(json.loads, labels_path().read_text().splitlines())
    return {r["title"] for r in rows if tells_price(r["title"], r.get("channel", ""))}


def events_path() -> Path:
    return labels_path().with_name(labels_path().name.replace("labels_", "events_"))


def load_events() -> dict[date, dict[str, str]]:
    """{dia: {titular: hecho}}"""
    if not events_path().exists():
        return {}
    rows = map(json.loads, events_path().read_text().splitlines())
    return {date.fromisoformat(r["day"]): r["events"] for r in rows}


def classify(headlines: dict[date, list[dict]]) -> None:
    done = load_labels()
    days = sorted(headlines)
    # Dias salteados (1 de cada 4, luego los demas): si se corta, lo hecho cubre todo el año.
    order = [d for offset in range(4) for d in days[offset::4]]
    pending = [a["title"] for d in order for a in headlines[d] if a["title"] not in done]
    pending = list(dict.fromkeys(pending))
    print(f"{len(pending)} titulares por clasificar con {OLLAMA_MODEL}", flush=True)
    start = time.time()
    with labels_path().open("a") as out, ThreadPoolExecutor(max_workers=6) as pool:
        # Varios hilos solo aceleran si Ollama tiene OLLAMA_NUM_PARALLEL > 1.
        results = pool.map(lambda t: score_article(t.rsplit(" - ", 1)[0], ""), pending)
        for i, (title, result) in enumerate(zip(pending, results), 1):
            if result["label"]:
                out.write(json.dumps({"title": title, "label": result["label"],
                                      "channel": result["channel"]}, ensure_ascii=False) + "\n")
                out.flush()
            if i % 200 == 0:
                print(f"  {i}/{len(pending)}  {(time.time() - start) / i:.2f} s/titular", flush=True)


# --- Analisis ------------------------------------------------------------

def relevant(articles: list[dict], labels: dict[str, str], events: dict[str, str]) -> list[dict]:
    """Los titulares que cuentan en la señal, con el formato de NewsCache.recent.

    El archivo no da la hora, asi que todos tienen la misma antiguedad.
    """
    return [{"article_hash": a["title"], "event_id": events.get(a["title"]), "title": a["title"],
             "source": "GNews", "sentiment": labels[a["title"]], "channel": "",
             "sentiment_value": SENTIMENT_VALUE_MAP[labels[a["title"]]], "age_hours": 0.0}
            for a in articles if labels.get(a["title"]) in SENTIMENT_VALUE_MAP]


def group(headlines: dict[date, list[dict]]) -> None:
    """Agrupa los titulares de cada dia que cuentan el mismo hecho, como hace el programa."""
    labels, done = load_labels(), load_events()
    with events_path().open("a") as out:
        for day in sorted(set(headlines) - set(done)):
            events = assign_events(relevant(headlines[day], labels, {}))
            out.write(json.dumps({"day": str(day), "events": events}, ensure_ascii=False) + "\n")
            out.flush()


def daily_score(articles: list[dict], labels: dict[str, str], events: dict[str, str]) -> float | None:
    """Puntaje del dia, con la misma funcion que usa el programa para la señal de 24 h."""
    counted = relevant(articles, labels, events)
    return rolling_signal(counted)["score"] if len(counted) >= 3 else None


def pct(a: float | None, b: float | None) -> float | None:
    return (b / a - 1) * 100 if a and b else None


def spearman(pairs: list[tuple[float, float]]) -> float:
    try:
        return st.correlation(*zip(*pairs), method="ranked")
    except st.StatisticsError:
        return 0.0


def evaluate(pairs: list[tuple[float, float]]) -> str:
    """Correlacion de rangos con intervalo del 95 % y acierto de direccion."""
    rng = random.Random(0)
    boot = sorted(spearman(rng.choices(pairs, k=len(pairs))) for _ in range(1000))
    directional = [(s, r) for s, r in pairs if s and r]
    hits = sum((s > 0) == (r > 0) for s, r in directional)
    n = len(directional)
    if not n:
        return f"n={len(pairs):3}  sin dias con direccion"
    # Acierto esperable sin informacion. No es 50 %: si el precio sube mas dias de los
    # que baja y la señal suele ser alcista, coinciden a menudo por casualidad.
    signal_up = sum(s > 0 for s, _ in directional) / n
    price_up = sum(r > 0 for _, r in directional) / n
    chance = signal_up * price_up + (1 - signal_up) * (1 - price_up)
    margin = 196 * (0.25 / n) ** 0.5
    return (f"n={len(pairs):3}  corr={spearman(pairs):+.2f} [{boot[25]:+.2f}, {boot[974]:+.2f}]  "
            f"direccion={100 * hits / n:.0f}% (azar {100 * chance:.0f} ±{margin:.0f})")


def build_rows(days: list[date], headlines: dict, labels: dict, events: dict, prices: dict,
               price_titles: set[str] = frozenset()) -> list[dict]:
    wti = prices["WTI"]
    etfs = {}
    for name in ("USO", "BNO"):
        bars = prices[name]
        # {dia: (apertura, cierre, apertura del dia de mercado siguiente)}
        etfs[name] = {t.date(): (o, c, nxt[1] if nxt else None)
                      for (t, o, c), nxt in zip(bars, bars[1:] + [None])}
    rows = []
    for day in days:
        when = datetime(day.year, day.month, day.day, DECISION_HOUR_UTC, tzinfo=timezone.utc)
        articles = headlines.get(day, [])
        now = price_at(wti, when)
        row = {
            "day": day,
            "facts": daily_score([a for a in articles if a["title"] not in price_titles],
                                 labels, events.get(day, {})),
            "price": daily_score([a for a in articles if a["title"] in price_titles],
                                 labels, events.get(day, {})),
            "ANTES   WTI 24 h previas": pct(price_at(wti, when - timedelta(days=1)), now),
            "DESPUES WTI 4 h": pct(now, price_at(wti, when + timedelta(hours=4))),
            "DESPUES WTI 24 h": pct(now, price_at(wti, when + timedelta(days=1))),
        }
        for name in ("USO", "BNO"):
            opened, closed, next_open = etfs[name].get(day, (None, None, None))
            row[f"DESPUES {name} mismo dia"] = pct(opened, closed)
            row[f"DESPUES {name} a la apertura sig."] = pct(opened, next_open)
        rows.append(row)
    return rows


def report(rows: list[dict]) -> None:
    targets = [k for k in rows[0] if k not in ("day", "facts", "price")]

    def table(title: str, predictor) -> None:
        print(f"\n{title}")
        for target in targets:
            pairs = [(predictor(r), r[target]) for r in rows
                     if predictor(r) is not None and r[target] is not None]
            if len(pairs) >= 20:
                print(f"  {target:33} {evaluate(pairs)}")

    scored = [r for r in rows if r["facts"] is not None]
    print(f"\nDias con señal: {len(scored)}, del {scored[0]['day']} al {scored[-1]['day']}")
    table("SEÑAL DE HECHOS (la principal del programa)", lambda r: r["facts"])
    table("TITULARES QUE CUENTAN EL PRECIO", lambda r: r["price"])
    table("REFERENCIA: repetir el movimiento de las 24 h previas, sin noticias",
          lambda r: r["ANTES   WTI 24 h previas"])

    print("\nMovimiento medio posterior segun la señal (USO, apertura a apertura):")
    for name, test in (("alcista (> +0.5)", lambda s: s > 0.5), ("neutral", lambda s: -0.5 <= s <= 0.5),
                       ("bajista (< -0.5)", lambda s: s < -0.5)):
        moves = [r["DESPUES USO a la apertura sig."] for r in scored
                 if test(r["facts"]) and r["DESPUES USO a la apertura sig."] is not None]
        if len(moves) >= 5:
            error = st.stdev(moves) / len(moves) ** 0.5
            print(f"  {name:18} n={len(moves):3}  {st.mean(moves):+.2f}% (±{1.96 * error:.2f})")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--days", type=int, default=250, help="Dias de mercado a evaluar")
    parser.add_argument("--report-only", action="store_true", help="No descarga titulares ni clasifica")
    args = parser.parse_args()
    DATA.mkdir(exist_ok=True)

    # USO y BNO son fondos que siguen al WTI y al Brent. No se usa BZ=F (Brent por
    # hora) porque Yahoo mezcla contratos y crea saltos falsos de mas del 10 %.
    prices = {"WTI": load_prices("CL=F", "1h"), "USO": load_prices("USO", "1d"),
              "BNO": load_prices("BNO", "1d")}
    today = datetime.now(timezone.utc).date()
    days = [t.date() for t, _, _ in prices["USO"] if t.date() < today][-args.days:]

    if args.report_only:
        headlines = {d: fetch_headlines(d) for d in days if (DATA / "headlines_v2" / f"{d}.json").exists()}
    else:
        with ThreadPoolExecutor(max_workers=3) as pool:
            headlines = dict(zip(days, pool.map(fetch_headlines, days)))
        print(f"{sum(map(len, headlines.values()))} titulares de {len(days)} dias", flush=True)
        classify(headlines)
        group(headlines)

    report(build_rows(days, headlines, load_labels(), load_events(), prices, load_price_titles()))


if __name__ == "__main__":
    main()
