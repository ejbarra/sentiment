import json
import logging
import sys
from collections import Counter
from datetime import datetime, timezone

import requests

from config import NO_EFFECT, OLLAMA_BASE_URL, OLLAMA_MODEL, ROLLING_MIN_EVENTS, ROLLING_WINDOW_HOURS
from graph import build_graph
from market import current_volatility
from news_cache import NewsCache
from nodes.aggregator import rolling_signal

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    datefmt="%H:%M:%S",
    stream=sys.stdout,
)
logger = logging.getLogger("main")


def check_model() -> str | None:
    """Devuelve un mensaje de error si Ollama o el modelo no estan disponibles."""
    try:
        resp = requests.post(f"{OLLAMA_BASE_URL}/api/show", json={"model": OLLAMA_MODEL}, timeout=10)
    except requests.exceptions.RequestException:
        return f"Ollama no responde en {OLLAMA_BASE_URL}. Inicialo con: ollama serve"
    if not resp.ok:
        return f"El modelo {OLLAMA_MODEL} no esta instalado. Instalalo con: ollama pull {OLLAMA_MODEL}"
    return None


def print_rolling(rolling: dict) -> None:
    print(f"\nSIGNAL, LAST {ROLLING_WINDOW_HOURS} H    : {rolling['signal'].upper()}")
    print(f"Score             : {rolling['score']:+.2f}  (-2 bearish / +2 bullish)")
    few = "  <- few events, the signal is unstable" if rolling["events"] < ROLLING_MIN_EVENTS else ""
    print(f"Events            : {rolling['events']}, from {rolling['articles']} articles{few}")
    print(f"Left out          : {rolling['ignored']} articles with no effect on crude")
    if rolling["drivers"]:
        print("Main drivers:")
        for driver in rolling["drivers"]:
            print(f"  {driver}")


def print_volatility(volatility: dict | None) -> None:
    print("\nExpected move (OVX index, says how much, not which way):")
    if not volatility:
        print("  not available (could not get market data)")
        return
    v = volatility
    print(f"  OVX {v['ovx']} at the {v['ovx_date']} close, higher than {v['ovx_percentile']}% of the last year")
    print(f"  USO high-low range, next session: typically {v['typical_range_pct']}%,"
          f" 1 day in 10 above {v['high_range_pct']}%")
    print(f"  (from the {v['similar_days']} days with the most similar OVX)")


def print_report(state: dict) -> None:
    sep = "-" * 60
    print(f"\n{sep}")
    print(f"OIL SENTIMENT REPORT  ({OLLAMA_MODEL})")
    print(sep)
    print(f"Timestamp         : {state.get('run_timestamp', '')}")
    print(f"Raw articles      : {len(state.get('raw_articles', []))}")
    print(f"Discarded         : {state.get('discarded_count', 0)}")
    print(f"Expired (>24h)    : {state.get('expired_count', 0)}")
    print(f"Lang discarded    : {state.get('language_discarded_count', 0)}")
    print(f"Duplicates        : {state.get('duplicate_count', 0)}")

    scored = state.get("scored_articles", [])

    failed = state.get("failed_count", 0)
    print(f"Analyzed          : {len(scored)}")
    if failed:
        print(f"FAILED            : {failed}  (excluded from the signal; will be retried next run)")
    if not scored:
        reason = "the model failed on every article" if failed else "no new articles since the last run"
        print(f"This run only     : NO DATA ({reason})")
        print_rolling(state["rolling"])
        print_volatility(state.get("market_volatility"))
        print(sep)
        return
    print(f"This run only     : {state.get('aggregate_signal', '').upper()} ({state.get('aggregate_score', 0.0):+.2f})")
    print_rolling(state["rolling"])
    print_volatility(state.get("market_volatility"))

    if scored:
        lang_counts = Counter(a.get("idioma_detectado", "?") for a in scored)
        feed_counts = Counter(a.get("source", "?") for a in scored)
        sent_counts = Counter(a.get("sentiment", "?") for a in scored)

        print(f"\nLanguages: {dict(lang_counts)}")
        print(f"Sentiments: {dict(sent_counts)}")
        print(f"\nFeeds with articles:")
        for feed, cnt in feed_counts.most_common():
            print(f"  {feed}: {cnt}")

    if scored:
        print(f"\nAll scored articles ({len(scored)}):")
        for a in scored:
            lang = a.get("idioma_detectado", "?")
            print(
                f"  [{lang:2s}] [{a['sentiment'].upper():16s}] {a['sentiment_score']:+.2f}"
                f" [{a['impact_level'].upper():6s}] {a['title'][:60]}"
            )
            effect = "no effect on crude, not counted: " if a.get("channel") == NO_EFFECT else ""
            print(f"         {effect}{a['impact_reason']}")
    print(sep)


def main() -> None:
    error = check_model()
    if error:
        sys.exit(error)

    logger.info("building graph")
    graph = build_graph()

    logger.info("running pipeline")
    final_state = graph.invoke({})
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

    with open("output.json", "w", encoding="utf-8") as f:
        json.dump(final_state, f, ensure_ascii=False, indent=2, default=str)
    logger.info("output written to output.json")


if __name__ == "__main__":
    main()
