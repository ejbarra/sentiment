"""Grafica la tabla run_history de news_cache.db.

Uso:
    python plot_history.py                        # lee news_cache.db, guarda sentiment_history.png
    python plot_history.py --db otra_ruta.db
    python plot_history.py --output out.png --show
"""
import argparse
import json
import sqlite3
from datetime import datetime
from pathlib import Path

import matplotlib.dates as mdates
import matplotlib.pyplot as plt

DEFAULT_DB = Path(__file__).parent / "news_cache.db"

# Paleta divergente del skill de dataviz: azul (bullish) <-> rojo (bearish).
# Cada brazo es una rampa de un solo hue (mezclado hacia blanco, no hacia gris
# -- mezclar hacia gris desatura demasiado rapido y cae bajo el piso de chroma)
# validada con scripts/validate_palette.js --ordinal. El neutral usa el tono
# "muted ink" del chrome (3.50:1 contra la superficie) en vez de un gris mas
# claro que solo daba 1.75:1.
BLUE = "#2a78d6"
RED = "#e34948"
NEUTRAL = "#898781"
GRIDLINE = "#e1e0d9"
MUTED_INK = "#898781"
PRIMARY_INK = "#0b0b0b"
SURFACE = "#fcfcfb"

SENTIMENT_ORDER = ["bearish", "medium bearish", "neutral", "medium bullish", "bullish"]


def _blend(hex_a: str, hex_b: str, t: float) -> str:
    """Interpola linealmente entre dos colores hex. t=0 -> hex_a, t=1 -> hex_b."""
    a = tuple(int(hex_a[i:i + 2], 16) for i in (1, 3, 5))
    b = tuple(int(hex_b[i:i + 2], 16) for i in (1, 3, 5))
    mixed = tuple(round(a[c] + (b[c] - a[c]) * t) for c in range(3))
    return "#%02x%02x%02x" % mixed


# Rampa divergente de 5 pasos: cada brazo (rojo, azul) validado individualmente
# como ordinal de un solo hue; ver comentario arriba.
SENTIMENT_COLORS = {
    "bearish": RED,
    "medium bearish": _blend(RED, "#ffffff", 0.35),
    "neutral": NEUTRAL,
    "medium bullish": _blend(BLUE, "#ffffff", 0.35),
    "bullish": BLUE,
}

# Los tonos "medium" quedan bajo el piso de contraste 3:1 (regla de "relief"):
# se refuerzan con etiquetas directas de conteo sobre la barra.
LOW_CONTRAST_LABELS = {"medium bearish", "medium bullish"}


def load_runs(db_path: Path) -> list[dict]:
    conn = sqlite3.connect(str(db_path))
    rows = conn.execute(
        """SELECT run_timestamp, aggregate_signal, aggregate_score, raw_articles,
                  analyzed_articles, discarded_count, duplicate_count, expired_count,
                  language_discarded_count, sentiment_breakdown, top_drivers
           FROM run_history ORDER BY run_timestamp"""
    ).fetchall()
    conn.close()

    runs = []
    for r in rows:
        runs.append({
            "timestamp": datetime.fromisoformat(r[0]),
            "signal": r[1],
            "score": r[2],
            "raw_articles": r[3],
            "analyzed_articles": r[4],
            "discarded_count": r[5],
            "duplicate_count": r[6],
            "expired_count": r[7],
            "language_discarded_count": r[8],
            "sentiment_breakdown": json.loads(r[9]),
            "top_drivers": json.loads(r[10]),
        })
    return runs


def plot_history(runs: list[dict], output: Path, show: bool) -> None:
    # Las corridas sin articulos nuevos guardan score=0.0 / signal=neutral por
    # default (ver aggregate_node), pero no representan una lectura real del
    # mercado -- se excluyen del grafico para no falsear la serie.
    real_runs = [r for r in runs if r["analyzed_articles"] > 0]
    skipped = len(runs) - len(real_runs)

    if not real_runs:
        print("No hay corridas con articulos analizados todavia -- nada que graficar.")
        if skipped:
            print(f"({skipped} corrida(s) sin articulos nuevos fueron excluidas)")
        return

    times = [r["timestamp"] for r in real_runs]
    scores = [r["score"] for r in real_runs]

    fig, (ax_score, ax_mix) = plt.subplots(
        2, 1, figsize=(11, 7), sharex=True,
        gridspec_kw={"height_ratios": [1.1, 1]},
        facecolor=SURFACE,
    )

    # --- Panel superior: score agregado en el tiempo (divergente) ---
    ax_score.set_facecolor(SURFACE)
    ax_score.axhline(0, color=NEUTRAL, linewidth=1, zorder=1)
    for level, label in ((1.5, "bullish"), (0.5, "medium bullish"),
                          (-0.5, "medium bearish"), (-1.5, "bearish")):
        ax_score.axhline(level, color=GRIDLINE, linewidth=1, linestyle=(0, (2, 2)), zorder=1)

    ax_score.plot(times, scores, color=PRIMARY_INK, linewidth=2, zorder=3,
                  marker="o", markersize=7, markerfacecolor=SURFACE, markeredgewidth=2)
    ax_score.fill_between(times, scores, 0, where=[s >= 0 for s in scores],
                           color=BLUE, alpha=0.18, interpolate=True, zorder=2)
    ax_score.fill_between(times, scores, 0, where=[s <= 0 for s in scores],
                           color=RED, alpha=0.18, interpolate=True, zorder=2)

    ax_score.set_ylim(-2.2, 2.2)
    ax_score.set_ylabel("Aggregate score", color=PRIMARY_INK)
    ax_score.set_title("Oil Sentiment — Run History", color=PRIMARY_INK,
                        fontsize=14, fontweight="bold", loc="left")
    ax_score.tick_params(colors=MUTED_INK)
    for spine in ("top", "right"):
        ax_score.spines[spine].set_visible(False)
    for spine in ("left", "bottom"):
        ax_score.spines[spine].set_color(GRIDLINE)

    # --- Panel inferior: mezcla de sentimientos por corrida (barras apiladas) ---
    ax_mix.set_facecolor(SURFACE)
    if len(times) >= 2:
        # 70% del espaciado real minimo entre corridas (en dias, unidad del eje
        # de fechas de matplotlib) para que las barras nunca se toquen/solapen.
        deltas_days = [(times[i + 1] - times[i]).total_seconds() / 86400 for i in range(len(times) - 1)]
        bar_width = min(deltas_days) * 0.7
    else:
        bar_width = 0.1  # ~2.4h: ancho razonable para un unico punto
    bottoms = [0] * len(real_runs)
    for label in SENTIMENT_ORDER:
        counts = [r["sentiment_breakdown"].get(label, 0) for r in real_runs]
        ax_mix.bar(times, counts, bottom=bottoms, width=bar_width,
                   color=SENTIMENT_COLORS[label], label=label,
                   edgecolor=SURFACE, linewidth=1.5, zorder=2)

        # Relief rule: los tonos "medium" quedan bajo 3:1 de contraste, asi que
        # se refuerzan con la etiqueta de conteo directamente sobre el segmento.
        if label in LOW_CONTRAST_LABELS:
            for t, b, c in zip(times, bottoms, counts):
                if c > 0:
                    ax_mix.text(t, b + c / 2, str(c), ha="center", va="center",
                                fontsize=8, color=PRIMARY_INK, zorder=3)

        bottoms = [b + c for b, c in zip(bottoms, counts)]

    ax_mix.set_ylabel("Articles analyzed", color=PRIMARY_INK)
    ax_mix.tick_params(colors=MUTED_INK)
    ax_mix.legend(loc="upper center", bbox_to_anchor=(0.5, -0.18), ncol=5,
                  frameon=False, labelcolor=PRIMARY_INK, fontsize=9)
    for spine in ("top", "right"):
        ax_mix.spines[spine].set_visible(False)
    for spine in ("left", "bottom"):
        ax_mix.spines[spine].set_color(GRIDLINE)

    ax_mix.xaxis.set_major_formatter(mdates.DateFormatter("%m-%d %H:%M"))
    fig.autofmt_xdate(rotation=30)

    footnote = f"{len(real_runs)} run(s) plotted"
    if skipped:
        footnote += f" · {skipped} run(s) with no new articles excluded"
    fig.text(0.01, 0.01, footnote, color=MUTED_INK, fontsize=8)

    fig.tight_layout(rect=(0, 0.03, 1, 1))
    fig.savefig(output, dpi=150, facecolor=SURFACE)
    print(f"Grafico guardado en {output}")

    if show:
        plt.show()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=DEFAULT_DB, help="Ruta a news_cache.db")
    parser.add_argument("--output", type=Path, default=Path("sentiment_history.png"),
                         help="Archivo PNG de salida")
    parser.add_argument("--show", action="store_true", help="Abrir el grafico en una ventana")
    args = parser.parse_args()

    if not args.db.exists():
        print(f"No existe la base de datos: {args.db}")
        return

    runs = load_runs(args.db)
    if not runs:
        print("La tabla run_history esta vacia -- corre main.py primero.")
        return

    plot_history(runs, args.output, args.show)


if __name__ == "__main__":
    main()
