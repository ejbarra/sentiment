import argparse
import json
import logging
import signal
import sys
import webbrowser
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

import requests

from config import OLLAMA_BASE_URL, OLLAMA_MODEL, ROLLING_WINDOW_HOURS
from graph import build_graph
from market import current_volatility
from news_cache import NewsCache
from nodes.aggregator import rolling_signal
from report import ordered, print_report

OUTPUT = Path("output.json")
LOG = Path("last_run.log")

logger = logging.getLogger("main")


def setup_logging() -> None:
    """El detalle va a LOG; en la terminal solo los avisos, para que se pueda leer el reporte."""
    screen = logging.StreamHandler(sys.stdout)
    screen.setLevel(logging.WARNING)
    detail = logging.FileHandler(LOG, mode="w", encoding="utf-8")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
                        datefmt="%H:%M:%S", handlers=[screen, detail])


def check_model() -> str | None:
    """Devuelve un mensaje de error si Ollama o el modelo no estan disponibles."""
    try:
        resp = requests.post(f"{OLLAMA_BASE_URL}/api/show", json={"model": OLLAMA_MODEL}, timeout=10)
    except requests.exceptions.RequestException:
        return f"Ollama no responde en {OLLAMA_BASE_URL}. Inicialo con: ollama serve"
    if not resp.ok:
        return f"El modelo {OLLAMA_MODEL} no esta instalado. Instalalo con: ollama pull {OLLAMA_MODEL}"
    return None


def load_last_run() -> dict:
    try:
        return json.loads(OUTPUT.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        sys.exit("No hay una corrida guardada. Ejecuta primero: uv run main.py")


def open_article(number: int) -> None:
    """Abre en el navegador un articulo de la ultima corrida, por su numero en el reporte."""
    articles = ordered(load_last_run().get("scored_articles", []))
    if not 1 <= number <= len(articles):
        sys.exit(f"La ultima corrida tiene {len(articles)} articulos; no existe el {number}.")
    url = articles[number - 1].get("url", "")
    if not url.startswith(("http://", "https://")):
        sys.exit("Ese articulo no tiene un enlace valido.")
    webbrowser.open(url)


def run_pipeline() -> dict:
    """Ejecuta el grafo y avisa en que va: el detalle queda en LOG."""
    state: dict = {}
    print("Reading the feeds...", flush=True)
    for step in build_graph().stream({}, stream_mode="updates"):
        node, state = next(iter(step.items()))
        if node == "dedup" and state["filtered_articles"]:
            print(f"Classifying {len(state['filtered_articles'])} new articles...", flush=True)
        elif node == "score":
            print("Reading the original articles...", flush=True)
        elif node == "read":
            print("Grouping news of the same event...", flush=True)
    return state


def main() -> None:
    parser = argparse.ArgumentParser(description="Sentimiento de las noticias sobre el precio del crudo")
    parser.add_argument("--last", action="store_true", help="vuelve a mostrar el reporte de la ultima corrida")
    parser.add_argument("--open", type=int, metavar="N", help="abre en el navegador el articulo N de la ultima corrida")
    args = parser.parse_args()
    if args.open is not None:
        return open_article(args.open)
    if args.last:
        if hasattr(signal, "SIGPIPE"):
            signal.signal(signal.SIGPIPE, signal.SIG_DFL)  # salir de "less" a medias no es un error
        return print_report(load_last_run())

    setup_logging()
    error = check_model()
    if error:
        sys.exit(error)

    final_state = run_pipeline()
    final_state["market_volatility"] = current_volatility()
    cache = NewsCache()
    now = datetime.now(timezone.utc)
    rolling = final_state["rolling"] = rolling_signal(cache.recent(now, ROLLING_WINDOW_HOURS))

    print_report(final_state)

    scored = final_state.get("scored_articles", [])
    sentiment_breakdown = dict(Counter(a.get("sentiment", "?") for a in scored))

    cache.record_run(
        run_timestamp=final_state.get("run_timestamp", ""),
        aggregate_signal=final_state.get("aggregate_signal", ""),
        aggregate_score=final_state.get("aggregate_score", 0.0),
        raw_articles=len(final_state.get("raw_articles", [])),
        analyzed_articles=len(scored),
        discarded_count=final_state.get("discarded_count", 0),
        duplicate_count=final_state.get("duplicate_count", 0),
        expired_count=final_state.get("expired_count", 0),
        language_discarded_count=final_state.get("language_discarded_count", 0),
        sentiment_breakdown=sentiment_breakdown,
        top_drivers=final_state.get("top_drivers", []),
        model=OLLAMA_MODEL,
        failed_count=final_state.get("failed_count", 0),
        signal_24h=rolling["signal"],
        score_24h=rolling["score"],
        articles_24h=rolling["articles"],
        events_24h=rolling["events"],
    )
    cache.close()
    logger.info("run recorded in run_history")

    if not scored and OUTPUT.exists():
        logger.info("no new articles: output.json keeps the last run that had news")
        return  # para poder releerlas con --last y --open

    with OUTPUT.open("w", encoding="utf-8") as f:
        json.dump(final_state, f, ensure_ascii=False, indent=2, default=str)
    logger.info("output written to output.json")


if __name__ == "__main__":
    main()
