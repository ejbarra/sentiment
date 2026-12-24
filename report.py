"""El reporte que se lee en la terminal."""
import os
import re
import shutil
import sys
import textwrap
from collections import Counter
from datetime import datetime

from config import NO_EFFECT, OLLAMA_MODEL, ROLLING_MIN_EVENTS, ROLLING_WINDOW_HOURS, UNCLEAR
from nodes.price_news import tells_price

MAX_WIDTH = 100  # lineas mas largas cansan al leer
INDENT = "     "
SECTIONS = ("SUPPLY AND DEMAND NEWS", "WHAT THE PRICE DID", "NO EFFECT ON CRUDE, NOT COUNTED")
STYLES = {"bold": "1", "dim": "2", "green": "32", "red": "31", "yellow": "33", "cyan": "36"}


def paint(text: str, *styles: str) -> str:
    if not sys.stdout.isatty() or os.environ.get("NO_COLOR"):
        return text
    return f"\033[{';'.join(STYLES[s] for s in styles)}m{text}\033[0m"


def signal_color(signal: str) -> str:
    return "green" if "bullish" in signal.lower() else "red" if "bearish" in signal.lower() else "yellow"


def _width() -> int:
    return min(shutil.get_terminal_size((MAX_WIDTH, 24)).columns, MAX_WIDTH)


def _clean(text: str) -> str:
    """Quita caracteres de control: un titular no debe poder dar ordenes a la terminal."""
    return re.sub(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]", "", text)


def _wrap(text: str, first: str = INDENT, rest: str = INDENT) -> str:
    """Parte el texto en lineas completas, respetando los parrafos."""
    paragraphs = [p for p in _clean(text).split("\n") if p.strip()]
    lines = [textwrap.fill(p, _width(), initial_indent=first if i == 0 else rest, subsequent_indent=rest,
                           break_long_words=False, break_on_hyphens=False)
             for i, p in enumerate(paragraphs)]
    return "\n".join(lines)


def _heading(text: str) -> str:
    return "\n" + paint(f"── {text} ".ljust(_width(), "─"), "bold")


def reading_text(article: dict) -> str:
    if article.get("reading"):
        return article["reading"]
    # Corridas guardadas antes de que existiera "reading". Google News solo repite el titular.
    return "" if article.get("source", "").startswith("GNews") else article.get("llm_summary", "")


def section(article: dict) -> int:
    """Posicion en SECTIONS."""
    if article.get("channel") == NO_EFFECT:
        return 2
    return int(tells_price(article["title"], article.get("channel", "")))


def ordered(scored: list[dict]) -> list[dict]:
    """Por seccion; en cada una, primero las que traen texto y las mas fuertes."""
    newest = sorted(scored, key=lambda a: a.get("published", ""), reverse=True)
    return sorted(newest, key=lambda a: (section(a), not reading_text(a), -abs(a["sentiment_value"])))


def _title_and_outlet(article: dict) -> tuple[str, str]:
    title, source = article["title"], article.get("source", "?")
    if source.startswith("GNews") and " - " in title:
        title, outlet = title.rsplit(" - ", 1)
        return title, f"{outlet}, via Google News"
    return title, source


def _age(article: dict, now: str) -> str:
    try:
        hours = (datetime.fromisoformat(now) - datetime.fromisoformat(article["published"])).total_seconds() / 3600
    except (KeyError, ValueError, TypeError):
        return ""
    return f" · {max(hours, 0):.0f}h ago"


def print_article(number: int, article: dict, now: str) -> None:
    title, outlet = _title_and_outlet(article)
    counted = article.get("channel") != NO_EFFECT
    print("\n" + paint(_wrap(title, f"{number:3}. "), "bold"))
    label = ""
    if article.get("channel") == UNCLEAR:
        label = paint("DIRECTION UNCLEAR, NOT COUNTED", "yellow", "bold") + " · "
    elif counted:
        label = paint(article["sentiment"].upper(), signal_color(article["sentiment"]), "bold") + " · "
    print(f"{INDENT}{label}{paint(_clean(outlet) + _age(article, now), 'dim')}")
    if text := reading_text(article):
        print(_wrap(text))
    if counted:
        print(paint(_wrap(f"Why: {article['impact_reason']}"), "cyan"))
    url = _clean(article.get("url", ""))
    if "news.google.com" not in url:  # esos enlaces tienen cientos de caracteres: se usa --open
        print(paint(f"{INDENT}{url}", "dim"))


def print_articles(scored: list[dict], now: str) -> None:
    if not scored:
        return
    print("\n" + _wrap("To read an article in the browser: uv run main.py --open NUMBER. Those that come from"
                      " Google News show only the headline. The model writes the summaries of the news that affects"
                      " crude and can make mistakes: check the original before relying on a detail.", "", ""))
    articles = list(enumerate(ordered(scored), 1))
    for i, heading in enumerate(SECTIONS):
        group = [(n, a) for n, a in articles if section(a) == i]
        if group:
            print(_heading(f"{heading} ({len(group)})"))
            for number, article in group:
                print_article(number, article, now)


def print_drivers(heading: str, drivers: list[str]) -> None:
    if drivers:
        print(heading)
        for driver in drivers:
            print(_wrap(driver, "  - ", "    "))


def print_facts(facts: dict) -> None:
    signal = paint(facts["signal"].upper(), signal_color(facts["signal"]), "bold")
    print(f"\nSUPPLY AND DEMAND, LAST {ROLLING_WINDOW_HOURS} H : {signal}")
    if facts["articles"]:
        few = "  <- few events, the signal is unstable" if facts["events"] < ROLLING_MIN_EVENTS else ""
        print(f"Score             : {facts['score']:+.2f}  (-2 bearish / +2 bullish)")
        print(f"Events            : {facts['events']}, from {facts['articles']} articles{few}")
    print_drivers("Main events:", facts["drivers"])


def print_price(price: dict | None, headlines: dict) -> None:
    print("\nPRICE, what already happened:")
    if price:
        print(f"  WTI ${price['wti']:.2f} on {price['date']}: {price['change_1d_pct']:+.1f}% in the last session,"
              f" {price['change_5d_pct']:+.1f}% in five (measured on USO)")
    else:
        print("  not available (could not get market data)")
    if headlines["articles"]:
        signal = paint(headlines["signal"].upper(), signal_color(headlines["signal"]))
        print(f"  Tone of the {headlines['articles']} price headlines: {signal} ({headlines['score']:+.2f})")
        print_drivers("  How they explain it:", headlines["drivers"][:3])


def print_signals(state: dict) -> None:
    signals = state.get("signals")
    if not signals:
        print("\nThis run was saved by an older version, without separate signals.")
        return
    facts, price = signals["facts"], signals["price"]
    print_facts(facts)
    print_price(state.get("market_price"), price)
    if "unclear" in signals:  # falta en los reportes guardados por versiones anteriores
        print(f"\nNot counted       : {signals['no_effect']} articles with no effect on crude,"
              f" {signals['unclear']} whose direction is unclear")
    if facts["score"] * price["score"] < 0 and min(abs(facts["score"]), abs(price["score"])) > 0.5:
        print("\n" + _wrap("Events and price point in opposite directions. The cause of the move may appear only in"
                           " the price headlines: read both.", "", ""))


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


def print_run(state: dict) -> None:
    scored = state.get("scored_articles", [])
    failed = state.get("failed_count", 0)
    print(f"Timestamp         : {state.get('run_timestamp', '')}")
    print(f"Articles          : {len(state.get('raw_articles', []))} read, {len(scored)} analyzed"
          f" ({state.get('discarded_count', 0)} off topic, {state.get('expired_count', 0)} older than 24h,"
          f" {state.get('duplicate_count', 0)} repeated,"
          f" {state.get('language_discarded_count', 0)} in other languages)")
    if failed:
        print(f"FAILED            : {failed}  (excluded from the signal; will be retried next run)")
    if not scored:
        reason = "the model failed on every article" if failed else "no new articles since the last run"
        print(f"No news to show   : {reason}")
        return
    feeds = Counter(a.get("source", "?") for a in scored).most_common()
    print(_wrap(", ".join(f"{feed} {count}" for feed, count in feeds), "Sources           : ", " " * 20))


def print_report(state: dict) -> None:
    """Las noticias van primero y la señal al final, donde queda la vista al terminar."""
    print_articles(state.get("scored_articles", []), state.get("run_timestamp", ""))
    print(_heading(f"OIL SENTIMENT REPORT ({OLLAMA_MODEL})"))
    print_run(state)
    print_signals(state)
    print_volatility(state.get("market_volatility"))
    print(paint("─" * _width(), "bold"))
