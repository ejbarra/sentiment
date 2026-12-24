"""Mide si las noticias anticipan CUANTO se movera el crudo, sin importar hacia donde.

La volatilidad se arrastra de un dia a otro, asi que cada indicador de noticias se
evalua despues de descontar lo que ya se sabia sin noticias: volatilidad reciente,
movimiento de la noche, indice OVX y dia de la semana.

Uso (despues de backtest.py, que clasifica los titulares):
    uv run backtest_volatility.py
"""
import json
import statistics as st
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone

import feedparser
import numpy as np
import requests

from backtest import DATA, DECISION_HOUR_UTC, daily_score, load_labels, load_prices, pct, price_at
from config import SENTIMENT_VALUE_MAP
from nodes.fetcher import _published_iso

# Medios cuyo archivo en Google News es parejo todo el año. Reuters, Bloomberg y WSJ
# quedan fuera: lo reciente llega al tope de 100 resultados y pareceria un salto.
VOLUME_QUERIES = {
    "medios": ["(oil OR crude) site:cnbc.com", "(oil OR crude) site:oilprice.com",
               "(oil OR crude) site:aljazeera.com"],
    "hechos": ["tanker attack", "OPEC output", "refinery outage OR fire"],
}
LOOKBACK = 20      # dias previos con los que se compara el volumen
FIRST_TRAIN = 100  # dias minimos de historia para la prueba fuera de muestra
FEATURES = {
    "medios": "salto en cantidad de noticias (medios)",
    "hechos": "salto en cantidad de noticias (hechos)",
    "tono": "intensidad del tono |señal|",
    "cambio": "cambio del tono respecto al dia previo",
    "desacuerdo": "desacuerdo entre titulares",
}


# --- Datos ---------------------------------------------------------------

def fetch_volume(day: date) -> dict[str, int]:
    """Titulares distintos publicados en las 24 h previas a la hora de decision."""
    path = DATA / "volume" / f"{day}.json"
    if path.exists():
        return json.loads(path.read_text())
    end = datetime(day.year, day.month, day.day, DECISION_HOUR_UTC, tzinfo=timezone.utc)
    start = end - timedelta(days=1)
    counts = {}
    for group, queries in VOLUME_QUERIES.items():
        titles = set()
        for query in queries:
            for attempt in range(4):
                resp = requests.get(
                    "https://news.google.com/rss/search",
                    params={"q": f"{query} after:{start.date()} before:{day}",
                            "hl": "en-US", "gl": "US", "ceid": "US:en"},
                    headers={"User-Agent": "OilSentimentBot/2.0"}, timeout=20,
                )
                if resp.ok:
                    break
                time.sleep(5 * (attempt + 1))
            resp.raise_for_status()
            for entry in feedparser.parse(resp.content).entries:
                published = _published_iso(entry)
                if published and start < datetime.fromisoformat(published) <= end:
                    titles.add(entry.get("title", "").lower())
        counts[group] = len(titles)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(counts))
    return counts


def load_daily(symbol: str) -> dict[date, dict]:
    resp = requests.get(
        f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}",
        params={"interval": "1d", "range": "2y"},
        headers={"User-Agent": "Mozilla/5.0"}, timeout=20,
    )
    resp.raise_for_status()
    result = resp.json()["chart"]["result"][0]
    quote = result["indicators"]["quote"][0]
    bars = {}
    for i, t in enumerate(result["timestamp"]):
        bar = {k: quote[k][i] for k in ("open", "high", "low", "close")}
        if None not in bar.values():
            bars[datetime.fromtimestamp(t, timezone.utc).date()] = bar
    return bars


def build(days: list[date], volume: dict, headlines: dict, labels: dict,
          uso: dict, ovx: dict, wti: list) -> dict[str, np.ndarray]:
    """Una fila por dia. Todo lo que no es objetivo se conoce a las 13:00 UTC."""
    calendar = sorted(uso)
    position = {d: i for i, d in enumerate(calendar)}
    log_range = {d: np.log(100 * np.log(b["high"] / b["low"])) for d, b in uso.items()}
    scores = {d: daily_score(headlines[d], labels) for d in days}

    rows = []
    for n, day in enumerate(days):
        i = position[day]
        if n < LOOKBACK or i + 1 >= len(calendar):
            continue
        yesterday = calendar[i - 1]
        when = datetime(day.year, day.month, day.day, DECISION_HOUR_UTC, tzinfo=timezone.utc)
        # 19:00 UTC: ultima hora del dia de mercado previo, en horario de verano o de invierno.
        evening = datetime(yesterday.year, yesterday.month, yesterday.day, 19, tzinfo=timezone.utc)
        overnight = pct(price_at(wti, evening), price_at(wti, when))
        previous = days[n - 1]
        values = [SENTIMENT_VALUE_MAP[labels[a["title"]]] for a in headlines[day] if a["title"] in labels]
        if None in (overnight, scores[day], scores[previous]) or yesterday not in ovx:
            continue

        row = {"day": day.toordinal()}
        for group in VOLUME_QUERIES:
            usual = st.median(volume[d][group] for d in days[n - LOOKBACK:n])
            row[group] = np.log((volume[day][group] + 1) / (usual + 1))
        row["tono"] = abs(scores[day])
        row["cambio"] = abs(scores[day] - scores[previous])
        row["desacuerdo"] = st.pstdev(values)
        # Lo que ya se sabia sin leer noticias.
        row["c_1d"] = log_range[yesterday]
        row["c_5d"] = np.mean([log_range[d] for d in calendar[i - 5:i]])
        row["c_22d"] = np.mean([log_range[d] for d in calendar[i - 22:i]])
        row["c_ovx"] = np.log(ovx[yesterday]["close"])
        row["c_noche"] = abs(overnight)
        row["c_lunes"] = float(day.weekday() == 0)
        row["c_miercoles"] = float(day.weekday() == 2)  # informe semanal de inventarios de la EIA
        # Objetivos.
        row["y_rango"] = log_range[day]
        row["y_24h"] = np.log(0.1 + abs(pct(uso[day]["open"], uso[calendar[i + 1]]["open"])))
        row["rango_pct"] = 100 * (uso[day]["high"] / uso[day]["low"] - 1)
        rows.append(row)
    return {k: np.array([r[k] for r in rows], dtype=float) for k in rows[0]}


# --- Analisis ------------------------------------------------------------

def residual(y: np.ndarray, x: np.ndarray) -> np.ndarray:
    design = np.column_stack([np.ones(len(y)), x])
    return y - design @ np.linalg.lstsq(design, y, rcond=None)[0]


def partial_corr(feature: np.ndarray, target: np.ndarray, controls: np.ndarray) -> float:
    a, b = residual(feature, controls), residual(target, controls)
    return float(np.corrcoef(a, b)[0, 1])


def bootstrap(feature, target, controls, draws: int = 2000) -> np.ndarray:
    rng = np.random.default_rng(0)
    n = len(target)
    samples = (rng.integers(0, n, n) for _ in range(draws))
    return np.array([partial_corr(feature[i], target[i], controls[i]) for i in samples])


def out_of_sample(target: np.ndarray, predictors: np.ndarray) -> np.ndarray:
    """Pronostico de cada dia con un modelo ajustado solo con los dias anteriores."""
    predictions = np.full(len(target), np.nan)
    for t in range(FIRST_TRAIN, len(target)):
        design = np.column_stack([np.ones(t), predictors[:t]])
        beta = np.linalg.lstsq(design, target[:t], rcond=None)[0]
        predictions[t] = beta[0] + predictors[t] @ beta[1:]
    return predictions


def r2(target: np.ndarray, predictions: np.ndarray) -> float:
    """Mejora frente a pronosticar siempre el promedio de lo ya visto."""
    t = np.arange(FIRST_TRAIN, len(target))
    naive = np.array([target[:i].mean() for i in t])
    return 1 - np.sum((target[t] - predictions[t]) ** 2) / np.sum((target[t] - naive) ** 2)


def report(data: dict[str, np.ndarray]) -> None:
    controls = np.column_stack([v for k, v in data.items() if k.startswith("c_")])
    targets = {"y_rango": "rango maximo-minimo de USO ese dia",
               "y_24h": "movimiento de USO hasta la apertura siguiente"}
    strict = 100 * 0.05 / (len(FEATURES) * len(targets))  # Bonferroni: se prueban 10 combinaciones
    half = len(data["day"]) // 2
    first, middle, last = (date.fromordinal(int(data["day"][i])) for i in (0, half, -1))
    print(f"\n{len(data['day'])} dias, del {first} al {last}. Rango diario medio de USO: "
          f"{data['rango_pct'].mean():.1f}%")
    print("corr = relacion del indicador con el movimiento, descontando lo que ya se sabia.")
    print(f"mitades = la misma relacion antes y despues del {middle}: si cambia de signo, no es estable.")
    print("pronostico = variacion explicada en dias que el modelo no habia visto.")

    for key, name in targets.items():
        target = data[key]

        def explained(predictors) -> str:
            return f"{100 * r2(target, out_of_sample(target, predictors)):+.1f}%"

        print(f"\nOBJETIVO: {name}")
        print(f"  {'solo indice OVX':42} {'pronostico':>50} {explained(data['c_ovx'][:, None])}")
        print(f"  {'todo lo sabido sin noticias':42} {'pronostico':>50} {explained(controls)}")
        for feature, label in FEATURES.items():
            x = data[feature]
            draws = bootstrap(x, target, controls)
            low, high = np.percentile(draws, [2.5, 97.5])
            slow, shigh = np.percentile(draws, [strict / 2, 100 - strict / 2])
            halves = [partial_corr(x[part], target[part], controls[part])
                      for part in (slice(None, half), slice(half, None))]
            mark = " **" if slow > 0 or shigh < 0 else " *" if low > 0 or high < 0 else ""
            print(f"  + {label:40} corr {partial_corr(x, target, controls):+.2f} [{low:+.2f}, {high:+.2f}]  "
                  f"mitades {halves[0]:+.2f} {halves[1]:+.2f}  pronostico "
                  f"{explained(np.column_stack([controls, x]))}{mark}")
    print("\n*  distinto de cero con 95 % de confianza;  ** tambien al corregir por las 10 pruebas")

    print("\nRango medio de USO segun el salto en noticias del dia:")
    for group in VOLUME_QUERIES:
        cuts = np.quantile(data[group], [1 / 3, 2 / 3])
        level = np.digitize(data[group], cuts)
        print(f"  {group:8}" + "".join(
            f"  {name} {data['rango_pct'][level == i].mean():.1f}%"
            for i, name in enumerate(("pocas", "normal", "muchas"))))


def main() -> None:
    days = sorted(date.fromisoformat(p.stem) for p in (DATA / "headlines").glob("*.json"))
    if not days:
        raise SystemExit("Faltan los titulares clasificados: corre antes uv run backtest.py")
    headlines = {d: json.loads((DATA / "headlines" / f"{d}.json").read_text()) for d in days}
    with ThreadPoolExecutor(max_workers=6) as pool:
        volume = dict(zip(days, pool.map(fetch_volume, days)))
    uso, ovx = load_daily("USO"), load_daily("^OVX")
    days = [d for d in days if d in uso]
    report(build(days, volume, headlines, load_labels(), uso, ovx, load_prices("CL=F", "1h")))


if __name__ == "__main__":
    main()
